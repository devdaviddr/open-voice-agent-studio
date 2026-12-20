import type { components } from '@/gen/api'
import { formatMs, turnBreakdown } from '@/lib/latency'
import { api } from './client'
import { startSession, voiceIceServers, type IceServer, type SessionTarget } from './sessions'

type Event = components['schemas']['Event']

/** A voice-call failure with a message fit to show the builder. */
export class VoiceError extends Error {}

export type VoiceStatus = 'idle' | 'connecting' | 'live' | 'ended' | 'failed'

/** The runtime's SDP answer, echoed through the API proxy (voice DD-3). */
export type VoiceAnswer = { sdp: string; type: string; pc_id: string }

/** One trickle-ICE candidate as the PATCH route expects it (voice DD-3). */
export type IceCandidateBody = {
  candidate: string
  sdp_mid: string | null
  sdp_mline_index: number | null
}

/**
 * The RTCPeerConnection surface this client drives. Injectable so vitest can
 * run the full signaling choreography without a browser (voice T-8).
 */
export interface PeerLike {
  localDescription: { sdp: string; type: string } | null
  connectionState: string
  addTransceiver(track: MediaStreamTrack, init: { direction: 'sendrecv' }): void
  createOffer(): Promise<{ sdp: string; type: string }>
  setLocalDescription(desc: { sdp: string; type: string }): Promise<void>
  setRemoteDescription(desc: { sdp: string; type: string }): Promise<void>
  close(): void
  onicecandidate:
    | ((ev: {
        candidate: { candidate: string; sdpMid: string | null; sdpMLineIndex: number | null } | null
      }) => void)
    | null
  onconnectionstatechange: (() => void) | null
  ontrack: ((ev: { streams: MediaStream[] }) => void) | null
}

export type VoiceCallHandlers = {
  onStatus?: (status: VoiceStatus) => void
  onRemoteStream?: (stream: MediaStream) => void
  onError?: (message: string) => void
}

export type VoiceCallDeps = {
  /** Builds the peer connection; `iceServers` carries the TURN relay when the install has one. */
  peer: (iceServers: IceServer[]) => PeerLike
  getUserMedia: (constraints: MediaStreamConstraints) => Promise<MediaStream>
}

export type VoiceCall = {
  readonly status: VoiceStatus
  readonly sessionId: string | null
  readonly pcId: string | null
  readonly localStream: MediaStream | null
  /** User-gesture entry point (voice NFR-3): never call outside a click handler. */
  start: () => Promise<void>
  setMuted: (muted: boolean) => void
  end: () => void
}

/**
 * The console's WebRTC client (voice/1.0.0 FR-8, T-8): a port of the T-2 dev
 * mic page (apps/web/public/voice-mic.html) into a typed, testable module.
 * Flow: start a `mode: 'voice'` session, ask the browser for the mic, then
 * offer/answer + trickle ICE through the cookie-authenticated API proxy;
 * media itself flows peer-to-peer over host ICE (DD-3), or through the stack's TCP TURN relay
 * when the API hands out ICE servers (FR-11).
 */
export function createVoiceCall(
  opts: { agentId: string; target: SessionTarget; endUserId?: string | null },
  handlers: VoiceCallHandlers = {},
  deps: Partial<VoiceCallDeps> = {},
): VoiceCall {
  const peerFactory =
    deps.peer ??
    ((iceServers: IceServer[]) =>
      new RTCPeerConnection(iceServers.length ? { iceServers } : undefined) as unknown as PeerLike)
  const askMic =
    deps.getUserMedia ??
    ((constraints) => {
      if (!navigator.mediaDevices?.getUserMedia)
        return Promise.reject(
          new Error('This browser cannot capture audio; use a recent Chrome, Firefox or Safari.'),
        )
      return navigator.mediaDevices.getUserMedia(constraints)
    })

  let status: VoiceStatus = 'idle'
  let sessionId: string | null = null
  let pcId: string | null = null
  let peer: PeerLike | null = null
  let stream: MediaStream | null = null
  let micTrack: MediaStreamTrack | null = null
  const pending: IceCandidateBody[] = []

  const setStatus = (s: VoiceStatus) => {
    if (s === status) return
    status = s
    handlers.onStatus?.(s)
  }

  function teardown() {
    peer?.close()
    peer = null
    micTrack?.stop()
    stream?.getTracks().forEach((t) => t.stop())
    stream = null
    micTrack = null
  }

  async function sendIce(candidate: IceCandidateBody): Promise<void> {
    if (!sessionId || !pcId) return
    const { response } = await api.PATCH('/v1/sessions/{session_id}/voice/ice', {
      params: { path: { session_id: sessionId } },
      body: { pc_id: pcId, candidates: [candidate] },
    })
    // A lost candidate costs a slower connect, not the call: report, keep going.
    if (!response.ok) handlers.onError?.(`ICE candidate rejected (${response.status}).`)
  }

  async function start(): Promise<void> {
    if (peer) throw new VoiceError('A voice call is already running.')
    setStatus('connecting')
    // 1. A voice-mode session row; the API mints it and scopes it to the workspace.
    try {
      const s = await startSession({
        agent_id: opts.agentId,
        target: opts.target,
        mode: 'voice',
        end_user_id: opts.endUserId ?? null,
      })
      sessionId = s.session_id
    } catch (e) {
      setStatus('failed')
      throw e
    }
    try {
      // 2. Mic permission (FR-8): the browser prompts here; refusal ends the attempt.
      try {
        stream = await askMic({ audio: true })
      } catch {
        throw new VoiceError('Microphone access was blocked. Allow it for this site and call again.')
      }
      micTrack = stream.getAudioTracks()[0] ?? null
      if (!micTrack) throw new VoiceError('No microphone was found on this device.')

      // Behind a TCP-only forwarder (macOS with Colima) the call's UDP never arrives, so the
      // media rides a TURN relay the browser reaches over TCP (FR-11). Fetched before the offer:
      // relay candidates are gathered when the local description is set.
      const peerConn = peerFactory(await voiceIceServers(sessionId))
      peer = peerConn
      peerConn.addTransceiver(micTrack, { direction: 'sendrecv' })
      peerConn.ontrack = (ev) => {
        const remote = ev.streams[0]
        if (remote) handlers.onRemoteStream?.(remote)
      }
      // Register before setLocalDescription: ICE gathering starts there and
      // early candidates would be lost (same order as the T-2 dev mic page).
      peerConn.onicecandidate = (ev) => {
        if (!ev.candidate) return // RFC 8840 end-of-candidates: nothing to send.
        const body: IceCandidateBody = {
          candidate: ev.candidate.candidate,
          sdp_mid: ev.candidate.sdpMid,
          sdp_mline_index: ev.candidate.sdpMLineIndex,
        }
        if (pcId) void sendIce(body).catch(() => handlers.onError?.('Could not send an ICE candidate.'))
        else pending.push(body)
      }
      peerConn.onconnectionstatechange = () => {
        if (peerConn.connectionState === 'connected') setStatus('live')
        else if (peerConn.connectionState === 'failed') setStatus('failed')
        else if (peerConn.connectionState === 'closed' && status !== 'ended') setStatus('ended')
      }

      // 3. Offer/answer through the API proxy (POST, DD-3).
      await peerConn.setLocalDescription(await peerConn.createOffer())
      const offer = peerConn.localDescription
      if (!offer) throw new VoiceError('Could not create the call offer.')
      const { data, error, response } = await api.POST('/v1/sessions/{session_id}/voice/offer', {
        params: { path: { session_id: sessionId } },
        body: { sdp: offer.sdp, type: offer.type },
      })
      const answer = parseAnswer(data)
      if (!response.ok || !answer) {
        const detail =
          error && typeof error === 'object' && 'detail' in error && typeof error.detail === 'string'
            ? error.detail
            : `Voice signaling failed (${response.status}).`
        throw new VoiceError(detail)
      }
      pcId = answer.pc_id

      // 4. Answer + trickle ICE (PATCH per candidate); flush the early queue.
      await peerConn.setRemoteDescription({ sdp: answer.sdp, type: answer.type })
      for (const candidate of pending.splice(0))
        await sendIce(candidate).catch(() => handlers.onError?.('Could not send an ICE candidate.'))
    } catch (e) {
      teardown()
      setStatus('failed')
      throw e
    }
  }

  return {
    get status() {
      return status
    },
    get sessionId() {
      return sessionId
    },
    get pcId() {
      return pcId
    },
    get localStream() {
      return stream
    },
    start,
    setMuted(muted: boolean) {
      if (micTrack) micTrack.enabled = !muted
    },
    end() {
      setStatus('ended')
      teardown()
    },
  }
}

function parseAnswer(value: unknown): VoiceAnswer | null {
  if (!value || typeof value !== 'object') return null
  const o = value as Record<string, unknown>
  if (typeof o.sdp !== 'string' || typeof o.type !== 'string' || typeof o.pc_id !== 'string') return null
  return { sdp: o.sdp, type: o.type, pc_id: o.pc_id }
}

/**
 * Speaking indicator (voice FR-8): watches one audio stream's level and reports
 * true/false transitions. Works for the remote (agent) and local (user) legs
 * without waiting on server-side speaking_* events (those arrive with T-6).
 */
export type SpeakingOptions = {
  audioContext?: () => AudioContextLike
  intervalMs?: number
  threshold?: number
  silencePolls?: number
}

export type AudioContextLike = {
  createAnalyser: () => {
    fftSize: number
    connect: () => void
    disconnect: () => void
    getByteTimeDomainData: (out: Uint8Array) => void
  }
  createMediaStreamSource: (stream: MediaStream) => {
    connect: (dest: unknown) => void
    disconnect: () => void
  }
}

export function watchSpeaking(
  stream: MediaStream,
  onSpeaking: (speaking: boolean) => void,
  opts: SpeakingOptions = {},
): () => void {
  const ctx = (opts.audioContext ?? (() => new AudioContext() as unknown as AudioContextLike))()
  const analyser = ctx.createAnalyser()
  analyser.fftSize = 512
  ctx.createMediaStreamSource(stream).connect(analyser)
  const intervalMs = opts.intervalMs ?? 150
  const threshold = opts.threshold ?? 0.06
  const silencePolls = opts.silencePolls ?? 2
  const buffer = new Uint8Array(analyser.fftSize)
  let speaking = false
  let silentStreak = 0
  const timer = window.setInterval(() => {
    analyser.getByteTimeDomainData(buffer)
    let sum = 0
    for (let i = 0; i < buffer.length; i++) {
      const v = (buffer[i] - 128) / 128
      sum += v * v
    }
    const rms = Math.sqrt(sum / buffer.length)
    if (rms > threshold) {
      silentStreak = 0
      if (!speaking) {
        speaking = true
        onSpeaking(true)
      }
    } else if (speaking && ++silentStreak >= silencePolls) {
      speaking = false
      onSpeaking(false)
    }
  }, intervalMs)
  return () => {
    window.clearInterval(timer)
    analyser.disconnect()
  }
}

/** Stored voice events → transcript rows (voice FR-8 live transcript, FR-6 shapes). */
export type VoiceTranscriptItem = { seq: number; kind: 'user' | 'agent'; text: string }

export function transcriptItems(events: Event[]): VoiceTranscriptItem[] {
  const items: VoiceTranscriptItem[] = []
  for (const e of events) {
    if (e.type === 'turn_abandoned') {
      // The caller went on: the piece before is part of the whole line stored next (natural-call FR-2).
      const last = items.findLastIndex((i) => i.kind === 'user')
      if (last >= 0) items.splice(last, 1)
      continue
    }
    if (e.type !== 'user_message' && e.type !== 'assistant_message') continue
    const text = e.payload?.text
    if (typeof text !== 'string' || !text.trim()) continue
    items.push({ seq: e.seq, kind: e.type === 'user_message' ? 'user' : 'agent', text })
  }
  return items
}

/** One turn's stored latency by stage; a stage the runtime could not time is null, never 0. */
export type TurnMs = {
  stt: number | null
  llm: number | null
  tts: number | null
  e2e: number | null
}

/**
 * Live call activity (v1-launch FR-14): stored voice events after `afterSeq` as the console shows
 * them, the same for a microphone or a simulated call. Spoken turns become transcript rows, each
 * `turn_latency` a latency line, and other engine events (nodes, tools, knowledge, errors) pass
 * through flat, as the text console receives them. Speaking-state events only drive indicators.
 */
export type VoiceFeedItem =
  | VoiceTranscriptItem
  | { seq: number; kind: 'latency'; text: string; ms: TurnMs }
  | { seq: number; kind: 'event'; event: Record<string, unknown> }

const QUIET_EVENTS = new Set(['speaking_started', 'speaking_stopped', 'user_speaking', 'token'])

export function voiceFeed(events: Event[], afterSeq = 0): VoiceFeedItem[] {
  const items: VoiceFeedItem[] = []
  for (const e of events) {
    if (e.seq <= afterSeq || QUIET_EVENTS.has(e.type)) continue
    if (e.type === 'user_message' || e.type === 'assistant_message') {
      items.push(...transcriptItems([e]))
    } else if (e.type === 'turn_latency') {
      const p = e.payload as {
        e2e_ms?: number | null
        stt_ms?: number | null
        llm_ms?: number | null
        tts_ms?: number | null
      }
      items.push({
        seq: e.seq,
        kind: 'latency',
        ms: { stt: p.stt_ms ?? null, llm: p.llm_ms ?? null, tts: p.tts_ms ?? null, e2e: p.e2e_ms ?? null },
        text: `turn latency ${formatMs(p.e2e_ms)} (${turnBreakdown({ seq: e.seq, ...e.payload })})`,
      })
    } else items.push({ seq: e.seq, kind: 'event', event: { type: e.type, ...e.payload } })
  }
  return items
}
