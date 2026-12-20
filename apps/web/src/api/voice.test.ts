import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  VoiceError,
  createVoiceCall,
  transcriptItems,
  voiceFeed,
  watchSpeaking,
  type PeerLike,
} from './voice'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const SID = '11111111-1111-1111-1111-111111111111'

class FakePeer implements PeerLike {
  localDescription: { sdp: string; type: string } | null = null
  remote: { sdp: string; type: string } | null = null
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
    // ICE gathering starts here: a candidate before the answer must be queued.
    this.onicecandidate?.({
      candidate: { candidate: 'cand-early', sdpMid: '0', sdpMLineIndex: 0 },
    })
  }
  async setRemoteDescription(desc: { sdp: string; type: string }) {
    this.remote = desc
  }
  close(): void {
    this.closed = true
    this.connectionState = 'closed'
  }
  connect(): void {
    this.connectionState = 'connected'
    this.onconnectionstatechange?.()
  }
  emitCandidate(candidate: string): void {
    this.onicecandidate?.({ candidate: { candidate, sdpMid: '0', sdpMLineIndex: 0 } })
  }
}

const fakeTrack = () => ({ kind: 'audio', enabled: true, stop: vi.fn() }) as unknown as MediaStreamTrack

const fakeStream = (track: MediaStreamTrack) =>
  ({
    getAudioTracks: () => [track],
    getTracks: () => [track],
  }) as unknown as MediaStream

type Call = { method: string; url: string; body: Record<string, unknown> | undefined }

/** Routes the generated client's fetches like the Vite /api proxy would. */
function stubApi(
  opts: { offer?: { status: number; body: unknown }; iceServers?: unknown; iceDown?: boolean } = {},
) {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const body =
        request.method === 'POST' || request.method === 'PATCH'
          ? ((await request.json()) as Record<string, unknown>)
          : undefined
      calls.push({ method: request.method, url: url.pathname, body })
      if (url.pathname === '/api/v1/sessions' && request.method === 'POST')
        return Response.json({ session_id: SID, stream_url: '/rt/stream' })
      if (url.pathname === `/api/v1/sessions/${SID}/voice/offer`) {
        const offer = opts.offer ?? {
          status: 200,
          body: { sdp: 'answer-sdp', type: 'answer', pc_id: 'pc-1' },
        }
        return Response.json(offer.body, { status: offer.status })
      }
      if (url.pathname === `/api/v1/sessions/${SID}/voice/ice-servers`) {
        if (opts.iceDown) throw new TypeError('network down')
        return opts.iceServers === undefined
          ? Response.json({ detail: 'no route' }, { status: 404 })
          : Response.json({ ice_servers: opts.iceServers })
      }
      if (url.pathname === `/api/v1/sessions/${SID}/voice/ice`) return Response.json({ ok: true })
      return Response.json({ detail: 'no route' }, { status: 404 })
    }),
  )
  return calls
}

function setup(
  opts: {
    offer?: { status: number; body: unknown }
    mic?: boolean
    iceServers?: unknown
    iceDown?: boolean
  } = {},
) {
  const calls = stubApi({ offer: opts.offer, iceServers: opts.iceServers, iceDown: opts.iceDown })
  const peerConfigs: unknown[] = []
  const peer = new FakePeer()
  const track = fakeTrack()
  const statuses: string[] = []
  const errors: string[] = []
  let remoteSeen: MediaStream | null = null
  const call = createVoiceCall(
    { agentId: 'agent-1', target: 'draft' },
    {
      onStatus: (s) => statuses.push(s),
      onError: (m) => errors.push(m),
      onRemoteStream: (s) => (remoteSeen = s),
    },
    {
      peer: (servers) => {
        peerConfigs.push(servers)
        return peer
      },
      getUserMedia: async () => {
        if (opts.mic === false) throw new DOMException('Permission denied', 'NotAllowedError')
        return fakeStream(track)
      },
    },
  )
  return { call, peer, track, statuses, errors, calls, peerConfigs, remote: () => remoteSeen }
}

describe('createVoiceCall (voice T-8, FR-8)', () => {
  it('starts a voice-mode session and answers the SDP offer through the API proxy', async () => {
    // voice FR-2 / DD-3 — same choreography as the T-2 dev mic page.
    const ctx = setup()
    await ctx.call.start()
    const start = ctx.calls.find((c) => c.url === '/api/v1/sessions')
    expect(start?.body).toMatchObject({ agent_id: 'agent-1', target: 'draft', mode: 'voice' })
    const offer = ctx.calls.find((c) => c.url.endsWith('/voice/offer'))
    expect(offer?.method).toBe('POST')
    expect(offer?.body).toEqual({ sdp: 'browser-sdp', type: 'offer' })
    expect(ctx.peer.remote).toEqual({ sdp: 'answer-sdp', type: 'answer' })
    expect(ctx.call.pcId).toBe('pc-1')
    expect(ctx.call.sessionId).toBe(SID)
    expect(ctx.peer.addedTracks).toEqual([ctx.track])
  })

  it('builds the peer with the TURN relay the API hands out (voice FR-11, AC-11)', async () => {
    const turn = [{ urls: ['turn:localhost:3478?transport=tcp'], username: '9:s', credential: 'c' }]
    const ctx = setup({ iceServers: turn })
    await ctx.call.start()
    expect(ctx.peerConfigs).toEqual([turn])
    // Fetched before the offer: relay candidates are gathered when the local description is set.
    const urls = ctx.calls.map((c) => c.url)
    expect(urls.indexOf(`/api/v1/sessions/${SID}/voice/ice-servers`)).toBeGreaterThan(-1)
    expect(urls.indexOf(`/api/v1/sessions/${SID}/voice/ice-servers`)).toBeLessThan(
      urls.indexOf(`/api/v1/sessions/${SID}/voice/offer`),
    )
  })

  it('falls back to host ICE when there is no relay or the lookup fails', async () => {
    for (const opts of [{ iceServers: [] }, {}, { iceDown: true }]) {
      const ctx = setup(opts)
      await ctx.call.start()
      expect(ctx.peerConfigs).toEqual([[]])
      expect(ctx.statuses).not.toContain('failed')
    }
  })

  it('reaches live only when the peer connection reports connected (FR-8 state)', async () => {
    const ctx = setup()
    await ctx.call.start()
    expect(ctx.statuses).toEqual(['connecting'])
    ctx.peer.connect()
    expect(ctx.statuses).toEqual(['connecting', 'live'])
    expect(ctx.call.status).toBe('live')
  })

  it('queues ICE candidates that gather before the answer, then trickles every one (DD-3)', async () => {
    const ctx = setup()
    await ctx.call.start()
    // 'cand-early' fired during setLocalDescription; this one arrives after.
    ctx.peer.emitCandidate('cand-late')
    const ice = () => ctx.calls.filter((c) => c.url.endsWith('/voice/ice'))
    await vi.waitFor(() => expect(ice()).toHaveLength(2))
    const iceCalls = ice()
    expect(iceCalls.map((c) => c.method)).toEqual(['PATCH', 'PATCH'])
    expect(iceCalls.map((c) => (c.body?.candidates as { candidate: string }[])[0].candidate)).toEqual([
      'cand-early',
      'cand-late',
    ])
    for (const c of iceCalls) expect(c.body).toMatchObject({ pc_id: 'pc-1' })
  })

  it('surfaces a blocked microphone permission readably (FR-8 mic permission)', async () => {
    const ctx = setup({ mic: false })
    await expect(ctx.call.start()).rejects.toBeInstanceOf(VoiceError)
    await expect(setup({ mic: false }).call.start()).rejects.toThrow(/Microphone access was blocked/)
    expect(ctx.statuses.at(-1)).toBe('failed')
    // No peer was ever created: nothing to hang up.
    expect(ctx.peer.closed).toBe(false)
  })

  it('reports failed voice signaling with the API message and tears the mic down', async () => {
    const ctx = setup({ offer: { status: 502, body: { detail: 'Runtime unreachable: ConnectError.' } } })
    await expect(ctx.call.start()).rejects.toThrow('Runtime unreachable: ConnectError.')
    expect(ctx.peer.closed).toBe(true)
    expect(ctx.track.stop).toHaveBeenCalled()
    expect(ctx.statuses.at(-1)).toBe('failed')
  })

  it('mute disables the mic track without ending the call (FR-8 mute)', async () => {
    const ctx = setup()
    await ctx.call.start()
    ctx.peer.connect()
    ctx.call.setMuted(true)
    expect(ctx.track.enabled).toBe(false)
    expect(ctx.peer.closed).toBe(false)
    expect(ctx.call.status).toBe('live')
    ctx.call.setMuted(false)
    expect(ctx.track.enabled).toBe(true)
  })

  it('ending closes the peer and stops the microphone (FR-8 end button)', async () => {
    const ctx = setup()
    await ctx.call.start()
    ctx.peer.connect()
    ctx.call.end()
    expect(ctx.peer.closed).toBe(true)
    expect(ctx.track.stop).toHaveBeenCalled()
    expect(ctx.statuses).toEqual(['connecting', 'live', 'ended'])
  })
})

describe('watchSpeaking (voice FR-8 speaking states)', () => {
  const ctxFor = (loud: () => boolean) => ({
    createAnalyser: () => ({
      fftSize: 8,
      connect: () => {},
      disconnect: vi.fn(),
      // loud is read every poll so the test can flip the signal mid-watch.
      getByteTimeDomainData: (out: Uint8Array) => {
        const level = loud() ? 200 : 128
        for (let i = 0; i < out.length; i++) out[i] = level
      },
    }),
    createMediaStreamSource: () => ({ connect: () => {}, disconnect: () => {} }),
  })

  it('flips speaking on when audio crosses the threshold and off after held silence', () => {
    vi.useFakeTimers()
    let loud = false
    const seen: boolean[] = []
    const stop = watchSpeaking(fakeStream(fakeTrack()), (s) => seen.push(s), {
      audioContext: () => ctxFor(() => loud),
      intervalMs: 100,
    })
    loud = true
    vi.advanceTimersByTime(100)
    expect(seen).toEqual([true])
    loud = false
    vi.advanceTimersByTime(100) // one silent poll is not enough (hysteresis)
    vi.advanceTimersByTime(100)
    expect(seen).toEqual([true, false])
    stop()
    vi.advanceTimersByTime(1000)
    expect(seen).toEqual([true, false])
  })
})

describe('transcriptItems (voice FR-8 live transcript)', () => {
  it('keeps only spoken turns from stored session events (FR-6 shapes)', () => {
    const at = new Date().toISOString()
    expect(
      transcriptItems([
        { seq: 1, type: 'user_message', payload: { text: 'hello' }, at },
        { seq: 2, type: 'node_enter', payload: { node_id: 'n1' }, at },
        { seq: 3, type: 'assistant_message', payload: { text: 'Hi there' }, at },
        { seq: 4, type: 'assistant_message', payload: { text: '   ' }, at },
      ]),
    ).toEqual([
      { seq: 1, kind: 'user', text: 'hello' },
      { seq: 3, kind: 'agent', text: 'Hi there' },
    ])
  })

  it('leaves out a piece the caller went on from, keeping the whole line (natural-call FR-2)', () => {
    const at = new Date().toISOString()
    expect(
      transcriptItems([
        { seq: 1, type: 'assistant_message', payload: { text: 'Hello.' }, at },
        { seq: 2, type: 'user_message', payload: { text: "It's 0491." }, at },
        { seq: 3, type: 'turn_abandoned', payload: { reason: 'caller_continued' }, at },
        { seq: 4, type: 'user_message', payload: { text: "It's 0491. Is she okay?" }, at },
      ]),
    ).toEqual([
      { seq: 1, kind: 'agent', text: 'Hello.' },
      { seq: 4, kind: 'user', text: "It's 0491. Is she okay?" },
    ])
  })
})

describe('voiceFeed (v1-launch T-6, FR-14 live call activity)', () => {
  it('turns stored call events into transcript, tool activity and latency, in order', () => {
    const at = new Date().toISOString()
    expect(
      voiceFeed(
        [
          { seq: 1, type: 'speaking_started', payload: { ts: 1 }, at },
          { seq: 2, type: 'assistant_message', payload: { text: 'Vet line, how can I help?' }, at },
          { seq: 3, type: 'speaking_stopped', payload: { ts: 2 }, at },
          { seq: 4, type: 'user_message', payload: { text: 'My dog ate chocolate.' }, at },
          { seq: 5, type: 'node_enter', payload: { node_id: 'emergency' }, at },
          { seq: 6, type: 'tool_call', payload: { call_id: 'c1', name: 'slack_post', arguments: {} }, at },
          { seq: 7, type: 'tool_result', payload: { call_id: 'c1', ok: true, status: 200 }, at },
          {
            seq: 8,
            type: 'turn_latency',
            payload: { e2e_ms: 812.4, stt_ms: 150, llm_ms: 400, tts_ms: 90 },
            at,
          },
          { seq: 9, type: 'user_speaking', payload: { state: 'started' }, at },
        ],
        3,
      ),
    ).toEqual([
      { seq: 4, kind: 'user', text: 'My dog ate chocolate.' },
      { seq: 5, kind: 'event', event: { type: 'node_enter', node_id: 'emergency' } },
      {
        seq: 6,
        kind: 'event',
        event: { type: 'tool_call', call_id: 'c1', name: 'slack_post', arguments: {} },
      },
      { seq: 7, kind: 'event', event: { type: 'tool_result', call_id: 'c1', ok: true, status: 200 } },
      {
        seq: 8,
        kind: 'latency',
        text: 'turn latency 812 ms (stt 150 · llm 400 · tts 90 ms)',
        ms: { stt: 150, llm: 400, tts: 90, e2e: 812.4 },
      },
    ])
  })
})
