import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CallLine } from '@/gen/api'
import type { PeerLike } from './voice'
import {
  callerVoice,
  createSimulatedCall,
  personaLines,
  scriptedLines,
  sessionCallLines,
  type CallerAudioContextLike,
  type LineSource,
  type SimulatedCallEnd,
} from './simulated-caller'

/*
 * The simulated caller (v1-launch T-6; FR-9, FR-10, FR-12–FR-15; AC-6, AC-7) is driven through its
 * public surface only: the voice client's injected peer, a fake WebAudio context standing in for the
 * browser's audio graph, the TTS proxy behind a stubbed fetch, and fake agent speaking events.
 */

const SID = '22222222-2222-2222-2222-222222222222'

class FakePeer implements PeerLike {
  localDescription: { sdp: string; type: string } | null = null
  connectionState = 'new'
  closed = false
  addedTracks: MediaStreamTrack[] = []
  onicecandidate: PeerLike['onicecandidate'] = null
  onconnectionstatechange: PeerLike['onconnectionstatechange'] = null
  ontrack: PeerLike['ontrack'] = null
  addTransceiver(track: MediaStreamTrack): void {
    this.addedTracks.push(track)
  }
  async createOffer() {
    return { sdp: 'browser-sdp', type: 'offer' }
  }
  async setLocalDescription(desc: { sdp: string; type: string }) {
    this.localDescription = desc
  }
  async setRemoteDescription() {}
  close(): void {
    this.closed = true
    this.connectionState = 'closed'
  }
  connect(): void {
    this.connectionState = 'connected'
    this.ontrack?.({ streams: [agentStream] })
    this.onconnectionstatechange?.()
  }
  /** The runtime hung up (the agent ended the call). */
  drop(): void {
    this.connectionState = 'closed'
    this.onconnectionstatechange?.()
  }
}

const fakeTrack = (id: string) =>
  ({ id, kind: 'audio', enabled: true, stop: vi.fn() }) as unknown as MediaStreamTrack
const fakeStream = (track: MediaStreamTrack) =>
  ({ getAudioTracks: () => [track], getTracks: () => [track] }) as unknown as MediaStream
const agentStream = fakeStream(fakeTrack('agent'))

/** One caller clip: a buffer source whose `ended` the test fires (or `stop()` fires). */
class FakeSource {
  buffer: { text: string } | null = null
  connected: unknown[] = []
  started = false
  stopped = false
  onended: (() => void) | null = null
  connect(node: unknown) {
    this.connected.push(node)
  }
  start() {
    this.started = true
  }
  stop() {
    this.stopped = true
    this.onended?.()
  }
  finish() {
    this.onended?.()
  }
}

class FakeAudioContext implements CallerAudioContextLike {
  readonly speakers = { name: 'speakers' }
  readonly callerTrack = fakeTrack('caller')
  readonly micNode = { name: 'call-mic', stream: fakeStream(this.callerTrack) }
  sources: FakeSource[] = []
  closed = false
  get destination() {
    return this.speakers
  }
  createMediaStreamDestination() {
    return this.micNode
  }
  createBufferSource() {
    const s = new FakeSource()
    this.sources.push(s)
    return s
  }
  async decodeAudioData(data: ArrayBuffer) {
    return { text: new TextDecoder().decode(data) }
  }
  async resume() {}
  async close() {
    this.closed = true
  }
  /** What the caller has said so far, in order. */
  said() {
    return this.sources.filter((s) => s.started).map((s) => s.buffer?.text)
  }
  playing() {
    return this.sources.at(-1)
  }
}

type TtsCall = { text: string; voice: string; speed: number }

/** Routes the client's fetches like the Vite /api proxy: sessions, signaling and the TTS proxy. */
function stubApi() {
  const tts: TtsCall[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const request = typeof input === 'string' ? new Request(new URL(input, location.origin), init) : input
      const path = new URL(request.url).pathname
      if (path === '/api/v1/tts') {
        const body = (await request.json()) as TtsCall
        tts.push(body)
        // The "audio" is the line itself, so the fake decoder can tell clips apart.
        return new Response(new TextEncoder().encode(body.text), { headers: { 'content-type': 'audio/wav' } })
      }
      if (path === '/api/v1/sessions') return Response.json({ session_id: SID, stream_url: '/rt/stream' })
      if (path === `/api/v1/sessions/${SID}/voice/offer`)
        return Response.json({ sdp: 'answer-sdp', type: 'answer', pc_id: 'pc-1' })
      if (path === `/api/v1/sessions/${SID}/voice/ice`) return Response.json({ ok: true })
      return Response.json({ detail: 'no route' }, { status: 404 })
    }),
  )
  return tts
}

function setup(
  opts: {
    turns?: string[]
    lines?: LineSource
    turnLimit?: number
    agentLineCount?: (signal: AbortSignal) => Promise<number>
  } = {},
) {
  const tts = stubApi()
  const peer = new FakePeer()
  const ctx = new FakeAudioContext()
  const ended: SimulatedCallEnd[] = []
  const lines: { text: string; turn: number }[] = []
  let agentSpeaking: ((speaking: boolean) => void) | null = null
  const sim = createSimulatedCall(
    {
      agentId: 'agent-1',
      target: 'draft',
      lines: opts.lines ?? scriptedLines(opts.turns ?? ['My dog ate chocolate.', 'About ten minutes ago.']),
      voice: { voice_id: 'am_adam', speed: 1 },
      turnLimit: opts.turnLimit,
      agentLineCount: opts.agentLineCount,
    },
    {
      onCallerLine: (text, turn) => lines.push({ text, turn }),
      onFinished: (reason) => ended.push(reason),
    },
    {
      peer: () => peer,
      audioContext: () => ctx,
      watchAgent: (stream, onSpeaking) => {
        expect(stream).toBe(agentStream)
        agentSpeaking = onSpeaking
        return () => (agentSpeaking = null)
      },
    },
  )
  /** A fake runtime speaking event for the agent's leg (speaking_started / speaking_stopped). */
  const agent = (speaking: boolean) => {
    if (!agentSpeaking) throw new Error('nobody is watching the agent')
    agentSpeaking(speaking)
  }
  /** Agent says one whole reply: starts, then stops. */
  const agentReply = async () => {
    agent(true)
    await vi.advanceTimersByTimeAsync(500)
    agent(false)
  }
  return { sim, peer, ctx, tts, ended, lines, agent, agentReply }
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('createSimulatedCall (v1-launch T-6)', () => {
  it('hands the caller audio to the call as its microphone and plays it through the speakers too (FR-13, AC-6)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    // The agent greets first; the caller waits for the greeting to finish, then a short pause.
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)

    // The agent hears only the caller: the one track sent is the synthetic stream's track.
    expect(c.peer.addedTracks).toEqual([c.ctx.callerTrack])
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.'])
    // The clip goes into the call and out of the speakers at the same moment.
    expect(c.ctx.playing()?.connected).toEqual([c.ctx.micNode, c.ctx.speakers])
    // Spoken through the TTS proxy in the caller's voice, not the agent's (FR-10).
    expect(c.tts).toEqual([{ text: 'My dog ate chocolate.', voice: 'am_adam', speed: 1 }])
    expect(c.lines).toEqual([{ text: 'My dog ate chocolate.', turn: 1 }])
  })

  it('never speaks over the agent: each line waits for the whole reply, pauses included (FR-12)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    c.ctx.playing()?.finish()

    // The agent has not answered yet (it is still hearing and thinking): the caller keeps quiet.
    await vi.advanceTimersByTimeAsync(5000)
    expect(c.ctx.said()).toHaveLength(1)

    // A breath in the middle of the reply is not the end of it.
    c.agent(true)
    await vi.advanceTimersByTimeAsync(400)
    c.agent(false)
    await vi.advanceTimersByTimeAsync(300)
    c.agent(true)
    await vi.advanceTimersByTimeAsync(5000)
    expect(c.ctx.said()).toHaveLength(1)

    c.agent(false)
    await vi.advanceTimersByTimeAsync(1500)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.', 'About ten minutes ago.'])
    expect(c.lines.map((l) => l.turn)).toEqual([1, 2])
  })

  it('does not take its turn while its own line is still playing (FR-12)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    // The agent barges in and stops while the caller's clip is still playing.
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(5000)
    expect(c.ctx.said()).toHaveLength(1)
  })

  it('drops a line the agent started to talk over while it was being written, and writes it again after the reply (FR-12)', async () => {
    // A slow model answers after the caller's patience (10 s) has run out: the caller starts on its
    // next line, the agent's reply then begins, and the line must not be spoken over it.
    const source = scriptedLines(['My dog ate chocolate.', 'About ten minutes ago.'])
    let agentNow: ((speaking: boolean) => void) | null = null
    const slow: LineSource = async (ctx) => {
      if (ctx.turn === 2 && agentNow && !slowOnce.done) {
        slowOnce.done = true
        agentNow(true) // the reply begins while this line is being fetched
      }
      return source(ctx)
    }
    const slowOnce = { done: false }
    const c = setup({ lines: slow })
    await c.sim.start()
    c.peer.connect()
    agentNow = c.agent
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    c.ctx.playing()?.finish() // line 1 said; the agent is still thinking
    await vi.advanceTimersByTimeAsync(10_500) // patience runs out: line 2 is fetched, the agent starts
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.']) // line 2 was not spoken over the reply
    expect(c.lines.map((l) => l.turn)).toEqual([1])
    c.agent(false)
    await vi.advanceTimersByTimeAsync(1500)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.', 'About ten minutes ago.'])
    expect(c.lines.map((l) => l.turn)).toEqual([1, 2]) // written again as turn 2, not turn 3
  })

  describe('with the session readable (live-chat run: a slow model must not be talked over)', () => {
    it('keeps quiet through a long gap mid-reply until the reply is complete, then answers after a short beat', async () => {
      let agentLines = 1 // the greeting
      const c = setup({ agentLineCount: async () => agentLines })
      await c.sim.start()
      c.peer.connect()
      await c.agentReply()
      await vi.advanceTimersByTimeAsync(1500)
      c.ctx.playing()?.finish() // line 1 said
      expect(c.ctx.said()).toEqual(['My dog ate chocolate.'])

      // The model is slow: the agent says a first sentence, then nothing for 6 s (more than the old
      // 1.2 s pause and the old 10 s patience combined would have forgiven).
      await vi.advanceTimersByTimeAsync(3000)
      c.agent(true)
      await vi.advanceTimersByTimeAsync(600)
      c.agent(false)
      await vi.advanceTimersByTimeAsync(6000)
      expect(c.ctx.said()).toEqual(['My dog ate chocolate.']) // no butting in

      // The reply completes (its line is stored) and is spoken; the caller answers a beat after.
      agentLines = 2
      c.agent(true)
      await vi.advanceTimersByTimeAsync(2000)
      expect(c.ctx.said()).toHaveLength(1)
      c.agent(false)
      await vi.advanceTimersByTimeAsync(300)
      expect(c.ctx.said()).toHaveLength(1)
      await vi.advanceTimersByTimeAsync(300)
      expect(c.ctx.said()).toEqual(['My dog ate chocolate.', 'About ten minutes ago.'])
    })

    it('has its next line written while the agent is still talking, so it answers at once (near real time)', async () => {
      let agentLines = 1
      const asked: number[] = []
      const source = scriptedLines(['My dog ate chocolate.', 'About ten minutes ago.'])
      const c = setup({
        agentLineCount: async () => agentLines,
        lines: async (ctx) => {
          asked.push(ctx.turn)
          return source(ctx)
        },
      })
      await c.sim.start()
      c.peer.connect()
      await c.agentReply()
      await vi.advanceTimersByTimeAsync(1500)
      c.ctx.playing()?.finish()
      expect(asked).toEqual([1])

      c.agent(true) // the agent starts its reply, and the reply's line is stored while it talks
      await vi.advanceTimersByTimeAsync(500)
      agentLines = 2
      await vi.advanceTimersByTimeAsync(1000) // the next poll sees the stored reply
      expect(asked).toEqual([1, 2]) // line 2 is already written, voiced and waiting
      expect(c.ctx.said()).toHaveLength(1) // but not spoken over the agent

      c.agent(false)
      await vi.advanceTimersByTimeAsync(600) // one short beat later: no fetching, no voicing to wait for
      expect(c.ctx.said()).toEqual(['My dog ate chocolate.', 'About ten minutes ago.'])
      expect(asked).toEqual([1, 2])
    })
  })

  it('takes its next turn after a long silence when the agent answered while its line still played (0.9.0 review)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    // The agent's whole reply starts and ends while the caller's clip is still playing.
    await c.agentReply()
    c.ctx.playing()?.finish()
    await vi.advanceTimersByTimeAsync(3000)
    expect(c.ctx.said()).toHaveLength(1) // a slow reply still gets time to arrive
    await vi.advanceTimersByTimeAsync(10_000)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.', 'About ten minutes ago.'])
  })

  /** Plays a whole call: the greeting, then each caller line answered by one agent reply. */
  async function converse(c: ReturnType<typeof setup>, replies: number) {
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    for (let i = 0; i < replies; i++) {
      await vi.advanceTimersByTimeAsync(1500)
      c.ctx.playing()?.finish()
      await c.agentReply()
    }
    await vi.advanceTimersByTimeAsync(1500)
  }

  it('hangs up by itself after the agent answers the last scripted turn (FR-12, AC-6)', async () => {
    const c = setup()
    await converse(c, 2)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.', 'About ten minutes ago.'])
    // Closing the peer is the runtime's cue to end and store the session, as for a microphone call.
    expect(c.peer.closed).toBe(true)
    expect(c.sim.call.status).toBe('ended')
    expect(c.ended).toEqual(['script_done'])
    expect(c.ctx.closed).toBe(true)
  })

  it('hangs up after the turn limit even when the script has more to say (FR-12)', async () => {
    const turns = Array.from({ length: 20 }, (_, i) => `Line ${i + 1}.`)
    const c = setup({ turns, turnLimit: 3 })
    await converse(c, 3)
    expect(c.ctx.said()).toEqual(['Line 1.', 'Line 2.', 'Line 3.'])
    expect(c.peer.closed).toBe(true)
    expect(c.ended).toEqual(['turn_limit'])
  })

  it('stops at 12 caller turns by default (FR-12)', async () => {
    const turns = Array.from({ length: 20 }, (_, i) => `Line ${i + 1}.`)
    const c = setup({ turns })
    await converse(c, 12)
    expect(c.ctx.said()).toHaveLength(12)
    expect(c.ended).toEqual(['turn_limit'])
  })

  it('Stop ends the call mid-turn: the clip is cut, the peer closes and the session ends (FR-15, AC-7)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    const clip = c.ctx.playing()
    expect(clip?.started).toBe(true)

    c.sim.stop()
    expect(clip?.stopped).toBe(true)
    expect(c.peer.closed).toBe(true)
    expect(c.sim.call.status).toBe('ended')
    expect(c.ctx.closed).toBe(true)
    expect(c.ended).toEqual(['stopped'])

    // Nothing more is said, whatever the agent does next.
    await vi.advanceTimersByTimeAsync(10_000)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.'])
  })

  it('Stop while a line is still being synthesised keeps that line unsaid (FR-15)', async () => {
    const c = setup()
    let release: () => void = () => {}
    const gate = new Promise<void>((r) => (release = r))
    const realFetch = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request | string, init?: RequestInit) => {
        if (typeof input === 'string' && input.endsWith('/v1/tts')) await gate
        return realFetch(input, init)
      }),
    )
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    c.sim.stop()
    release()
    await vi.advanceTimersByTimeAsync(1500)
    expect(c.ctx.said()).toEqual([])
    expect(c.ended).toEqual(['stopped'])
  })

  it('hangs up and says why when the caller voice cannot be synthesised (FR-10)', async () => {
    const errors: string[] = []
    const c = setup()
    const realFetch = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request | string, init?: RequestInit) =>
        typeof input === 'string' && input.endsWith('/v1/tts')
          ? Response.json({ detail: 'The text-to-speech service is not reachable.' }, { status: 502 })
          : realFetch(input, init),
      ),
    )
    const sim = createSimulatedCall(
      {
        agentId: 'agent-1',
        target: 'draft',
        lines: scriptedLines(['Hello?']),
        voice: { voice_id: 'am_adam', speed: 1 },
        greetingGraceMs: 1000,
      },
      { onError: (m) => errors.push(m), onFinished: (r) => c.ended.push(r) },
      { peer: () => c.peer, audioContext: () => c.ctx, watchAgent: () => () => {} },
    )
    await sim.start()
    c.peer.connect()
    await vi.advanceTimersByTimeAsync(3000)
    expect(errors).toEqual(['The simulated caller could not speak: Text-to-speech failed (502)'])
    expect(c.peer.closed).toBe(true)
    expect(c.ended).toEqual(['failed'])
  })

  it('speaks first when the agent has no greeting (FR-12)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await vi.advanceTimersByTimeAsync(2000)
    expect(c.ctx.said()).toEqual([])
    await vi.advanceTimersByTimeAsync(2000)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.'])
  })

  it('waits out a greeting that starts late but within the grace period (FR-12)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await vi.advanceTimersByTimeAsync(2500)
    c.agent(true)
    await vi.advanceTimersByTimeAsync(6000)
    expect(c.ctx.said()).toEqual([])
    c.agent(false)
    await vi.advanceTimersByTimeAsync(1500)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.'])
  })

  it('falls silent when the agent ends the call first (FR-12)', async () => {
    const c = setup()
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    c.ctx.playing()?.finish()
    // The agent says goodbye and the runtime hangs up before the caller's pause is over.
    await c.agentReply()
    c.peer.drop()
    await vi.advanceTimersByTimeAsync(5000)
    expect(c.ctx.said()).toEqual(['My dog ate chocolate.'])
    expect(c.ended).toEqual(['agent_ended'])
    expect(c.ctx.closed).toBe(true)
  })

  it('reports who is speaking, for the console call controls (FR-14)', async () => {
    const c = setup()
    const seen: string[] = []
    const sim = createSimulatedCall(
      {
        agentId: 'agent-1',
        target: 'draft',
        lines: scriptedLines(['Hi.']),
        voice: { voice_id: 'am_adam', speed: 1 },
      },
      {
        onAgentSpeaking: (b) => seen.push(`agent:${b}`),
        onCallerSpeaking: (b) => seen.push(`caller:${b}`),
      },
      {
        peer: () => c.peer,
        audioContext: () => c.ctx,
        watchAgent: (_stream, cb) => {
          agentCb = cb
          return () => {}
        },
      },
    )
    let agentCb: (b: boolean) => void = () => {}
    await sim.start()
    c.peer.connect()
    agentCb(true)
    agentCb(false)
    await vi.advanceTimersByTimeAsync(1500)
    c.ctx.playing()?.finish()
    await vi.advanceTimersByTimeAsync(0)
    expect(seen).toEqual(['agent:true', 'agent:false', 'caller:true', 'caller:false'])
  })

  it('does not hang up a call that never went live (FR-15)', async () => {
    const c = setup()
    const statuses: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ detail: 'Fix the problems in the draft first.' }, { status: 400 })),
    )
    const sim = createSimulatedCall(
      {
        agentId: 'agent-1',
        target: 'draft',
        lines: scriptedLines(['Hi.']),
        voice: { voice_id: 'am_adam', speed: 1 },
      },
      { onStatus: (s) => statuses.push(s), onFinished: (r) => c.ended.push(r) },
      { peer: () => c.peer, audioContext: () => c.ctx },
    )
    await expect(sim.start()).rejects.toThrow('Fix the problems in the draft first.')
    expect(statuses).toEqual(['connecting', 'failed'])
    expect(c.ended).toEqual(['failed'])
    expect(c.ctx.closed).toBe(true)
  })
})

/*
 * A persona scenario drives the same caller (v1-launch T-7; FR-11, FR-12): each line comes from the
 * caller-line endpoint, sent the call so far, and the caller hangs up after the line marked done.
 */
describe('personaLines (v1-launch T-7)', () => {
  const LINE_PATH = '/api/v1/agents/agent-1/scenarios/persona-1/caller-line'
  type Posted = { lines: { speaker: string; text: string }[] }

  /** The caller-line endpoint answering with `replies` in order; other routes as the stub API. */
  function stubCallerLine(replies: ({ say: string; done: boolean } | { status: number; detail: string })[]) {
    const posted: Posted[] = []
    const realFetch = globalThis.fetch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request | string, init?: RequestInit) => {
        if (typeof input !== 'string' && new URL(input.url).pathname === LINE_PATH) {
          posted.push((await input.json()) as Posted)
          const reply = replies.shift() ?? { status: 500, detail: 'no more replies' }
          return 'status' in reply
            ? Response.json({ detail: reply.detail }, { status: reply.status })
            : Response.json(reply)
        }
        return realFetch(input, init)
      }),
    )
    return posted
  }

  /** The greeting, then each caller line answered by one agent reply. */
  async function converse(c: ReturnType<typeof setup>, replies: number) {
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    for (let i = 0; i < replies; i++) {
      await vi.advanceTimersByTimeAsync(1500)
      c.ctx.playing()?.finish()
      await c.agentReply()
    }
    await vi.advanceTimersByTimeAsync(1500)
  }

  const greeting = { speaker: 'agent' as const, text: 'Willow Creek Vet Clinic, this is Riley.' }

  it('speaks the lines the persona gives, sending the call so far each time (FR-11)', async () => {
    const transcript: CallLine[] = [greeting]
    const c = setup({
      lines: personaLines({
        agentId: 'agent-1',
        scenarioId: 'persona-1',
        callSoFar: async () => [...transcript],
      }),
    })
    const posted = stubCallerLine([
      { say: 'Help, my dog ate a whole block of dark chocolate!', done: false },
      { say: 'Her name is Bella.', done: false },
    ])
    await c.sim.start()
    c.peer.connect()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)
    transcript.push(
      { speaker: 'caller', text: 'Help, my dog ate a whole block of dark chocolate!' },
      { speaker: 'agent', text: "I'm sorry. What's your dog's name?" },
    )
    c.ctx.playing()?.finish()
    await c.agentReply()
    await vi.advanceTimersByTimeAsync(1500)

    expect(c.ctx.said()).toEqual(['Help, my dog ate a whole block of dark chocolate!', 'Her name is Bella.'])
    expect(posted).toEqual([
      { lines: [greeting] },
      {
        lines: [
          greeting,
          { speaker: 'caller', text: 'Help, my dog ate a whole block of dark chocolate!' },
          { speaker: 'agent', text: "I'm sorry. What's your dog's name?" },
        ],
      },
    ])
  })

  it('hangs up by itself after the line where the persona is done (FR-12, AC-6)', async () => {
    const c = setup({
      lines: personaLines({ agentId: 'agent-1', scenarioId: 'persona-1', callSoFar: () => [] }),
    })
    const posted = stubCallerLine([
      { say: 'My dog ate dark chocolate, what do I do?', done: false },
      { say: "Okay, we're on our way. Thank you!", done: true },
      { say: 'This line is never asked for.', done: false },
    ])
    await converse(c, 2)
    expect(c.ctx.said()).toEqual([
      'My dog ate dark chocolate, what do I do?',
      "Okay, we're on our way. Thank you!",
    ])
    expect(posted).toHaveLength(2)
    expect(c.peer.closed).toBe(true)
    expect(c.sim.call.status).toBe('ended')
    expect(c.ended).toEqual(['script_done'])
  })

  it('hangs up at the turn limit when the persona never says it is done (FR-12)', async () => {
    const c = setup({
      lines: personaLines({ agentId: 'agent-1', scenarioId: 'persona-1', callSoFar: () => [] }),
      turnLimit: 2,
    })
    const posted = stubCallerLine([
      { say: 'Is anyone there?', done: false },
      { say: 'Hello?', done: false },
      { say: 'Still here.', done: false },
    ])
    await converse(c, 2)
    expect(c.ctx.said()).toEqual(['Is anyone there?', 'Hello?'])
    expect(posted).toHaveLength(2)
    expect(c.ended).toEqual(['turn_limit'])
  })

  it('hangs up without speaking when the persona is done with nothing to say (FR-12)', async () => {
    const c = setup({
      lines: personaLines({ agentId: 'agent-1', scenarioId: 'persona-1', callSoFar: () => [] }),
    })
    stubCallerLine([{ say: '  ', done: true }])
    await converse(c, 0)
    expect(c.ctx.said()).toEqual([])
    expect(c.ended).toEqual(['script_done'])
    expect(c.peer.closed).toBe(true)
  })

  it('ends the call and says why when the persona cannot answer (FR-11)', async () => {
    const errors: string[] = []
    const c = setup()
    stubCallerLine([{ status: 502, detail: 'The workspace LLM did not give the caller’s next line.' }])
    const sim = createSimulatedCall(
      {
        agentId: 'agent-1',
        target: 'draft',
        lines: personaLines({ agentId: 'agent-1', scenarioId: 'persona-1', callSoFar: () => [] }),
        voice: { voice_id: 'am_adam', speed: 1 },
        greetingGraceMs: 1000,
      },
      { onError: (m) => errors.push(m), onFinished: (r) => c.ended.push(r) },
      { peer: () => c.peer, audioContext: () => c.ctx, watchAgent: () => () => {} },
    )
    await sim.start()
    c.peer.connect()
    await vi.advanceTimersByTimeAsync(3000)
    expect(errors).toEqual([
      'The simulated caller could not speak: The workspace LLM did not give the caller’s next line.',
    ])
    expect(c.ctx.said()).toEqual([])
    expect(c.ended).toEqual(['failed'])
    expect(c.peer.closed).toBe(true)
  })
})

describe('sessionCallLines (v1-launch T-7, FR-11)', () => {
  it("reads the call so far from the session's stored turns, caller and agent in order", async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request | string) => {
        const path = typeof input === 'string' ? input : new URL(input.url).pathname
        if (path !== `/api/v1/sessions/${SID}`) return Response.json({ detail: 'no route' }, { status: 404 })
        return Response.json({
          events: [
            { seq: 1, type: 'node_enter', payload: { node_id: 'start' } },
            { seq: 2, type: 'assistant_message', payload: { text: 'Willow Creek Vet Clinic.' } },
            { seq: 3, type: 'speaking_stopped', payload: {} },
            { seq: 4, type: 'user_message', payload: { text: 'My dog ate chocolate.' } },
            { seq: 5, type: 'user_message', payload: { text: '   ' } },
            { seq: 6, type: 'assistant_message', payload: { text: 'Come in now.' } },
          ],
        })
      }),
    )
    expect(await sessionCallLines(SID)).toEqual([
      { speaker: 'agent', text: 'Willow Creek Vet Clinic.' },
      { speaker: 'caller', text: 'My dog ate chocolate.' },
      { speaker: 'agent', text: 'Come in now.' },
    ])
  })
})

describe('callerVoice (v1-launch T-6, FR-10)', () => {
  const voices = ['af_heart', 'af_bella', 'am_adam', 'bm_george']

  it("picks the first voice that is not the agent's", () => {
    expect(callerVoice(voices, 'af_heart')).toBe('af_bella')
    expect(callerVoice(voices, 'af_bella')).toBe('af_heart')
  })

  it("prefers the scenario's caller voice when it differs from the agent's", () => {
    expect(callerVoice(voices, 'af_heart', 'bm_george')).toBe('bm_george')
    expect(callerVoice(voices, 'af_heart', 'af_heart')).toBe('af_bella')
    expect(callerVoice(voices, 'af_heart', 'not_installed')).toBe('af_bella')
  })

  it('has nothing to offer when the agent has the only voice', () => {
    expect(callerVoice(['af_heart'], 'af_heart')).toBeNull()
    expect(callerVoice([], 'af_heart')).toBeNull()
  })
})
