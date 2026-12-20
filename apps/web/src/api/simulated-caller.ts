import type { CallLine } from '@/gen/api'
import { api, unwrap } from './client'
import type { SessionTarget } from './sessions'
import { synthesize as ttsSynthesize } from './tts'
import {
  createVoiceCall,
  transcriptItems,
  watchSpeaking,
  type AudioContextLike,
  type VoiceCall,
  type VoiceCallDeps,
  type VoiceCallHandlers,
} from './voice'

/**
 * Where the caller's next line comes from (v1-launch FR-11 seam). Resolves to the text to say, or
 * `null` when the caller has nothing more to say and hangs up. T-6 plays a scenario's scripted turns;
 * a persona source (T-7) generates each line from the call so far behind the same signature.
 */
export type LineSource = (ctx: { turn: number; signal: AbortSignal }) => Promise<string | null>

/** A scenario's scripted turns, in order (FR-11 scripted half). */
export function scriptedLines(turns: readonly string[]): LineSource {
  return async ({ turn }) => turns[turn - 1] ?? null
}

/**
 * A persona scenario's lines (v1-launch T-7; FR-11, FR-12): each one from the API, which plays the
 * persona with the workspace's LLM given the call so far. After the line the persona marks done, the
 * next turn resolves `null` without asking again, so the caller hangs up once the agent has answered.
 */
export function personaLines(opts: {
  agentId: string
  scenarioId: string
  /** The call so far, from the console's own transcript of this call. */
  callSoFar: (signal: AbortSignal) => CallLine[] | Promise<CallLine[]>
}): LineSource {
  let done = false
  return async ({ signal }) => {
    if (done) return null
    const lines = await opts.callSoFar(signal)
    const next = await unwrap(
      api.POST('/v1/agents/{agent_id}/scenarios/{scenario_id}/caller-line', {
        params: { path: { agent_id: opts.agentId, scenario_id: opts.scenarioId } },
        body: { lines },
        signal,
      }),
    )
    done = next.done
    return next.say.trim() || null
  }
}

/** The call so far as a session stores it: who said what, caller and agent, in order (FR-11). */
export async function sessionCallLines(sessionId: string, signal?: AbortSignal): Promise<CallLine[]> {
  const session = await unwrap(
    api.GET('/v1/sessions/{session_id}', { params: { path: { session_id: sessionId } }, signal }),
  )
  return transcriptItems(session.events).map((i) => ({
    speaker: i.kind === 'user' ? 'caller' : 'agent',
    text: i.text,
  }))
}

/**
 * The caller's Kokoro voice (FR-10): the scenario's own caller voice when it is installed and not the
 * agent's, else the first installed voice that isn't the agent's; `null` when there is none.
 */
export function callerVoice(
  voices: readonly string[],
  agentVoice: string,
  preferred?: string | null,
): string | null {
  if (preferred && preferred !== agentVoice && voices.includes(preferred)) return preferred
  return voices.find((v) => v !== agentVoice) ?? null
}

/** The WebAudio surface the caller drives; injectable so vitest runs without a browser. */
export type CallerAudioContextLike = {
  readonly destination: unknown
  createMediaStreamDestination(): { stream: MediaStream }
  createBufferSource(): {
    buffer: unknown
    onended: (() => void) | null
    connect(node: unknown): void
    start(): void
    stop(): void
  }
  decodeAudioData(data: ArrayBuffer): Promise<unknown>
  resume(): Promise<void>
  close(): Promise<void>
}

/**
 * Why a simulated call ended: the caller had nothing more to say (its script ran out, or its persona
 * was done) or the turn limit was reached (FR-12), the builder
 * pressed Stop (FR-15), the agent hung up first, or the call or the caller's voice failed.
 */
export type SimulatedCallEnd = 'script_done' | 'turn_limit' | 'stopped' | 'agent_ended' | 'failed'

export type SimulatedCallOptions = {
  agentId: string
  target: SessionTarget
  endUserId?: string | null
  lines: LineSource
  /** The caller's Kokoro voice, never the agent's (FR-10). */
  voice: { voice_id: string; speed: number }
  /** Hang up after this many caller lines (FR-12 backstop). */
  turnLimit?: number
  /** Quiet time after the agent stops before the caller answers. */
  pauseMs?: number
  /** How long to wait for an opening line before the caller speaks first. */
  greetingGraceMs?: number
  /** How long the caller waits for a reply after its line before speaking again (default 10 s). */
  replyWaitMs?: number
  /**
   * How many lines the agent has said in this call so far, read from the stored session. Given it,
   * the caller waits for the agent's reply to its line to be complete before answering, instead of
   * guessing from pauses in the audio, and has its next line ready while the agent talks.
   */
  agentLineCount?: (signal: AbortSignal) => Promise<number>
}

export type SimulatedCallHandlers = VoiceCallHandlers & {
  onCallerLine?: (text: string, turn: number) => void
  onFinished?: (reason: SimulatedCallEnd) => void
  onAgentSpeaking?: (speaking: boolean) => void
  onCallerSpeaking?: (speaking: boolean) => void
}

export type SimulatedCallDeps = Partial<Pick<VoiceCallDeps, 'peer'>> & {
  audioContext?: () => CallerAudioContextLike
  /** Reports the agent's speaking transitions on its audio leg. */
  watchAgent?: (stream: MediaStream, onSpeaking: (speaking: boolean) => void) => () => void
  synthesize?: (
    text: string,
    voice: { voice_id: string; speed: number },
    signal?: AbortSignal,
  ) => Promise<Blob>
}

export type SimulatedCall = {
  readonly call: VoiceCall
  /** User-gesture entry point: creates the audio graph and dials, like a microphone call. */
  start: () => Promise<void>
  /** The builder's Stop (FR-15): cuts the line being spoken and hangs up; the session ends. */
  stop: () => void
}

export const DEFAULT_TURN_LIMIT = 12

/** How many caller lines a call allows: the script's length, or the persona's own limit (FR-12). */
export function simulatedTurnLimit(
  caller: { kind: 'scripted'; turns: readonly string[] } | { kind: 'persona'; maxTurns: number },
): number {
  return caller.kind === 'scripted' ? caller.turns.length : caller.maxTurns
}
const DEFAULT_PAUSE_MS = 1200 // a breath between sentences of one reply is shorter
const DEFAULT_GREETING_GRACE_MS = 3000 // the voice eval player's grace (evals FR-10)
// A reply that came and went while the caller's own line played leaves nothing to hand the turn
// back, so after this long with the agent quiet the caller speaks again instead of the call
// stalling (0.9.0 review). Long enough for a slow local model's reply to start.
const DEFAULT_REPLY_WAIT_MS = 10_000
// With the session readable: how often to look for the agent's reply, how long to wait for one at
// most, and the pause between the agent finishing and the caller answering (a real caller's beat).
const REPLY_POLL_MS = 400
const REPLY_CAP_MS = 60_000
const HANDOFF_PAUSE_MS = 500

/**
 * A voice call in which the studio plays the caller (v1-launch T-6; FR-9, FR-12–FR-15). The caller
 * lives in the browser: each line is synthesised by the TTS proxy and played into a
 * `MediaStreamAudioDestinationNode` whose stream is the call's microphone, and through the speakers
 * at the same moment. The agent side is the ordinary voice session (NFR-2).
 */
export function createSimulatedCall(
  opts: SimulatedCallOptions,
  handlers: SimulatedCallHandlers = {},
  deps: SimulatedCallDeps = {},
): SimulatedCall {
  const synth = deps.synthesize ?? ttsSynthesize
  const pauseMs = opts.pauseMs ?? DEFAULT_PAUSE_MS
  const turnLimit = opts.turnLimit ?? DEFAULT_TURN_LIMIT
  const greetingGraceMs = opts.greetingGraceMs ?? DEFAULT_GREETING_GRACE_MS
  const replyWaitMs = opts.replyWaitMs ?? DEFAULT_REPLY_WAIT_MS
  const abort = new AbortController()
  let ctx: CallerAudioContextLike | null = null
  let mic: { stream: MediaStream } | null = null
  let turn = 0
  let agentSpeaking = false
  /** True from picking a line until its clip has finished playing. */
  let callerTurn = false
  let timer: number | undefined
  let unwatch: (() => void) | null = null
  let finished = false
  let wentLive = false
  let playing: { stop(): void } | null = null

  const call = createVoiceCall(
    { agentId: opts.agentId, target: opts.target, endUserId: opts.endUserId },
    {
      ...handlers,
      onStatus: (status) => {
        handlers.onStatus?.(status)
        if (status === 'ended' || status === 'failed') {
          finish(status === 'ended' ? 'agent_ended' : 'failed') // no-op when we hung up ourselves
          return
        }
        if (status === 'live') wentLive = true
        // Live: give the agent a moment to greet; if it doesn't, the caller opens (FR-12).
        if (status === 'live' && turn === 0 && !agentSpeaking)
          timer = window.setTimeout(() => void takeTurn(), greetingGraceMs)
      },
      onRemoteStream: (stream) => {
        handlers.onRemoteStream?.(stream)
        const watch =
          deps.watchAgent ??
          ((s, cb) => watchSpeaking(s, cb, { audioContext: () => ctx as unknown as AudioContextLike }))
        unwatch = watch(stream, onAgentSpeaking)
      },
    },
    {
      peer: deps.peer,
      getUserMedia: async () => {
        if (!mic) throw new Error('The caller audio is not ready.')
        return mic.stream
      },
    },
  )

  // Hand-off, when the console can read the session (`agentLineCount`): the caller waits until the
  // agent's reply is *complete* (its line is stored: the model has finished, so a slow model's pause
  // between sentences is not taken for the end) and has been heard, then speaks after a short
  // pause. The next line is written and voiced while the agent is still talking, so it is ready to
  // play the moment the agent stops. Without it, the older timer rules apply.
  let replyBase: number | null = null // the agent's line count when the caller last spoke
  let replyDone = false
  let agentSpokeSince = false
  let poll: number | undefined
  let prepared: Promise<ReadyLine> | null = null

  type ReadyLine = { text: string; buffer: unknown } | { text: null }

  function stopPoll() {
    window.clearInterval(poll)
    poll = undefined
  }

  async function countAgentLines(): Promise<number | null> {
    if (!opts.agentLineCount) return null
    try {
      return await opts.agentLineCount(abort.signal)
    } catch {
      return null // cannot read the session: fall back to the timer rules
    }
  }

  function watchForReply() {
    stopPoll()
    const since = Date.now()
    poll = window.setInterval(() => {
      void (async () => {
        if (finished) return stopPoll()
        const n = await countAgentLines()
        if (finished || poll === undefined) return
        const capped = Date.now() - since > REPLY_CAP_MS
        if (!capped && (n === null || replyBase === null || n <= replyBase)) return
        stopPoll()
        replyDone = true
        if (capped) agentSpokeSince = true
        prepare()
        handOff()
      })()
    }, REPLY_POLL_MS)
  }

  /** Write and voice the next line now, while the agent is still talking. */
  function prepare() {
    if (prepared || callerTurn || finished || turn >= turnLimit) return
    const next = makeLine(turn + 1)
    prepared = next
    next.catch(() => {}) // a failure surfaces when the turn consumes it
  }

  function handOff() {
    if (finished || callerTurn || agentSpeaking || !replyDone || !agentSpokeSince) return
    window.clearTimeout(timer)
    timer = window.setTimeout(() => void takeTurn(), opts.pauseMs ?? HANDOFF_PAUSE_MS)
  }

  function onAgentSpeaking(speaking: boolean) {
    if (finished) return
    agentSpeaking = speaking
    handlers.onAgentSpeaking?.(speaking)
    window.clearTimeout(timer)
    if (replyBase !== null) {
      // Waiting on the agent's reply to the caller's line.
      if (speaking) agentSpokeSince = true
      else handOff()
      return
    }
    // Only the agent going quiet *after* the caller's line hands the turn back.
    if (!speaking && !callerTurn) timer = window.setTimeout(() => void takeTurn(), pauseMs)
  }

  /** The line for a turn, written and voiced: a `null` text means the caller has nothing to say. */
  async function makeLine(forTurn: number): Promise<ReadyLine> {
    const text = await opts.lines({ turn: forTurn, signal: abort.signal })
    if (text === null) return { text: null }
    return { text, buffer: await voice(text) }
  }

  async function takeTurn() {
    if (agentSpeaking || callerTurn) return
    callerTurn = true
    stopPoll()
    try {
      if (turn >= turnLimit) return finish('turn_limit')
      turn += 1
      const ready = await (prepared ?? makeLine(turn))
      prepared = null
      if (abort.signal.aborted) return
      if (ready.text === null) return finish('script_done')
      const { text } = ready
      replyBase = await countAgentLines() // before speaking: the reply to this line is the next one
      replyDone = false
      agentSpokeSince = false
      // The agent may have started its reply while the line was being written and voiced (a slow
      // model answers late): then the line is dropped, not spoken over it, and written afresh,
      // with the whole reply to go on, once the agent is quiet again (FR-12).
      if (!(await play(ready.buffer, () => handlers.onCallerLine?.(text, turn)))) {
        turn -= 1
        replyBase = null
      }
    } catch (e) {
      prepared = null
      if (abort.signal.aborted) return // Stop cut the request short.
      handlers.onError?.(`The simulated caller could not speak: ${(e as Error).message}`)
      finish('failed')
    } finally {
      callerTurn = false
      if (!finished && !agentSpeaking) {
        window.clearTimeout(timer)
        if (replyBase !== null) watchForReply()
        else timer = window.setTimeout(() => void takeTurn(), replyWaitMs)
      } else if (!finished && replyBase !== null) watchForReply()
    }
  }

  /** Voice one line into a decoded clip. */
  async function voice(text: string): Promise<unknown> {
    const signal = abort.signal
    if (!ctx) return null
    const clip = await synth(text, opts.voice, signal)
    const data = await clip.arrayBuffer()
    if (signal.aborted) return null
    return ctx.decodeAudioData(data)
  }

  /** Play a clip; false when the agent began to speak first, so nothing was said. */
  async function play(buffer: unknown, onStart: () => void): Promise<boolean> {
    if (!ctx || !mic || abort.signal.aborted || buffer === null) return true
    if (agentSpeaking) return false
    onStart()
    const source = ctx.createBufferSource()
    source.buffer = buffer
    // One clip, two outputs: into the call as its microphone, and out of the speakers (FR-13).
    source.connect(mic)
    source.connect(ctx.destination)
    playing = source
    handlers.onCallerSpeaking?.(true)
    await new Promise<void>((done) => {
      source.onended = () => done()
      source.start()
    })
    playing = null
    handlers.onCallerSpeaking?.(false)
    return true
  }

  /** Hang up: the closed peer is the runtime's cue to end and store the session (FR-14). */
  function finish(reason: SimulatedCallEnd) {
    if (finished) return
    finished = true
    window.clearTimeout(timer)
    stopPoll()
    abort.abort()
    playing?.stop()
    playing = null
    unwatch?.()
    unwatch = null
    // A call that failed before going live has already torn itself down.
    if (call.status !== 'ended' && (wentLive || call.status !== 'failed')) call.end()
    void ctx?.close().catch(() => {})
    handlers.onFinished?.(reason)
  }

  return {
    call,
    async start() {
      // Created inside the click handler so the browser lets it play (plan §Risks, autoplay).
      ctx = (deps.audioContext ?? (() => new AudioContext() as unknown as CallerAudioContextLike))()
      mic = ctx.createMediaStreamDestination()
      void ctx.resume().catch(() => {})
      await call.start()
    },
    stop: () => finish('stopped'),
  }
}
