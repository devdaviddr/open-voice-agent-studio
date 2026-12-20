import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { livePollInterval, NotRunnableError, sessionQuery } from '@/api/sessions'
import { createVoiceCall, VoiceError, watchSpeaking, type VoiceCall } from '@/api/voice'
import { watchLevel } from './audio-level'
import type { ChatInput } from './chat'

export type CallStatus = 'idle' | 'connecting' | 'live' | 'ended'

/**
 * Call in the chat view (live-chat FR-6): a real-time voice session against the live version. The
 * orb follows whoever is talking (listening for the user, speaking for the agent) and the panel and
 * transcript read the session's stored events, polled every 500 ms while the call is live.
 */
export function useChatCall({
  agentId,
  dispatch,
  onError,
}: {
  agentId: string
  dispatch: (input: ChatInput) => void
  onError: (message: string) => void
}) {
  const [status, setStatus] = useState<CallStatus>('idle')
  const [sessionId, setSessionId] = useState<string | null>(null)
  const call = useRef<VoiceCall | null>(null)
  const watchers = useRef<(() => void)[]>([])
  const lastSeq = useRef(0)
  const levels = useRef({ you: 0, agent: 0 })
  const speaker = useRef<HTMLAudioElement | null>(null)

  const { data, refetch } = useQuery({
    ...sessionQuery(sessionId ?? ''),
    enabled: status === 'live' && Boolean(sessionId),
    refetchInterval: livePollInterval(true),
    retry: false,
  })
  useEffect(() => {
    for (const e of data?.events ?? []) {
      if (e.seq <= lastSeq.current) continue
      lastSeq.current = e.seq
      dispatch({ type: 'event', event: { ...(e.payload as Record<string, unknown>), type: e.type } })
    }
  }, [data, dispatch])
  // The closing reply and the end are stored just after the call drops: read them once more.
  useEffect(() => {
    if (status !== 'ended' || !sessionId) return
    const t = window.setTimeout(() => void refetch(), 1500)
    return () => window.clearTimeout(t)
  }, [status, sessionId, refetch])
  useEffect(() => () => end(), []) // eslint-disable-line react-hooks/exhaustive-deps

  function level(side: 'you' | 'agent', value: number) {
    levels.current[side] = value
    dispatch({ type: 'level', value: Math.max(levels.current.you, levels.current.agent) })
  }

  function quiet() {
    for (const stop of watchers.current.splice(0)) stop()
    levels.current = { you: 0, agent: 0 }
    dispatch({ type: 'mic', on: false })
    dispatch({ type: 'audio', playing: false })
  }

  /** From a click only: the microphone prompt and playback ride the user gesture. */
  async function start() {
    quiet()
    lastSeq.current = 0
    setSessionId(null)
    setStatus('connecting')
    const c = createVoiceCall(
      { agentId, target: 'live' },
      {
        onStatus: (s) => {
          if (s === 'live') {
            setStatus('live')
            dispatch({ type: 'note', text: 'Call started' })
          } else if (s === 'ended' || s === 'failed') {
            if (s === 'failed') onError('The call dropped. Start it again to keep talking.')
            if (call.current === c) {
              // Ended from the other side (the agent hung up, or the line dropped).
              call.current = null
              dispatch({ type: 'note', text: 'Call ended' })
            }
            quiet()
            setStatus('ended')
          }
        },
        onRemoteStream: (stream) => {
          const el = speaker.current ?? new Audio()
          speaker.current = el
          el.srcObject = stream
          void el.play().catch(() => {})
          watchers.current.push(
            watchSpeaking(stream, (playing) => dispatch({ type: 'audio', playing })),
            watchLevel(stream, (v) => level('agent', v)),
          )
        },
        onError,
      },
    )
    call.current = c
    try {
      await c.start()
      setSessionId(c.sessionId)
      const local = c.localStream
      if (local)
        watchers.current.push(
          watchSpeaking(local, (on) => dispatch({ type: 'mic', on })),
          watchLevel(local, (v) => level('you', v)),
        )
    } catch (e) {
      call.current = null
      setStatus('idle')
      onError(
        e instanceof NotRunnableError
          ? `${e.message} (${e.issues.length} problems)`
          : e instanceof VoiceError
            ? e.message
            : String(e),
      )
    }
  }

  function end() {
    const c = call.current
    call.current = null // first: the ended status this causes is ours, not the other side's
    if (c) dispatch({ type: 'note', text: 'Call ended' })
    c?.end()
    if (speaker.current) speaker.current.srcObject = null
    quiet()
    setStatus((s) => (s === 'idle' ? s : 'ended'))
  }

  return { status, start, end, active: status === 'connecting' || status === 'live' }
}
