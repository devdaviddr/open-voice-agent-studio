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

  function onAgentSpeaking(speaking: boolean) {
    if (finished) return
    agentSpeaking = speaking
    handlers.onAgentSpeaking?.(speaking)
    window.clearTimeout(timer)
    // Only the agent going quiet *after* the caller's line hands the turn back.
    if (!speaking && !callerTurn) timer = window.setTimeout(() => void takeTurn(), pauseMs)
  }

  async function takeTurn() {
    if (agentSpeaking || callerTurn) return
    callerTurn = true
    try {
      if (turn >= turnLimit) return finish('turn_limit')
      turn += 1
      const text = await opts.lines({ turn, signal: abort.signal })
      if (abort.signal.aborted) return
      if (text === null) return finish('script_done')
      // The agent may have started its reply while the line was being written and voiced (a slow
      // model answers late): then the line is dropped, not spoken over it, and written afresh,
      // with the whole reply to go on, once the agent is quiet again (FR-12).
      if (!(await say(text, () => handlers.onCallerLine?.(text, turn)))) turn -= 1
    } catch (e) {
      if (abort.signal.aborted) return // Stop cut the request short.
      handlers.onError?.(`The simulated caller could not speak: ${(e as Error).message}`)
      finish('failed')
    } finally {
      callerTurn = false
      if (!finished && !agentSpeaking) {
        window.clearTimeout(timer)
        timer = window.setTimeout(() => void takeTurn(), replyWaitMs)
      }
    }
  }

  /** Voice and play one line; false when the agent began to speak first, so nothing was said. */
  async function say(text: string, onStart: () => void): Promise<boolean> {
    const signal = abort.signal
    if (!ctx || !mic) return true
    const clip = await synth(text, opts.voice, signal)
    const data = await clip.arrayBuffer()
    if (signal.aborted) return true
    const buffer = await ctx.decodeAudioData(data)
    if (signal.aborted) return true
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
