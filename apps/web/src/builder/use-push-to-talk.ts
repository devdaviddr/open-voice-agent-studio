import { useEffect, useRef, useState } from 'react'
import { SttError, transcribe } from '@/api/stt'

const MAX_CLIP_MS = 60_000

/**
 * Record a clip and transcribe it with Whisper (MVP FR-23), for any text box. The test console
 * keeps its own copy because it also animates the canvas while listening.
 */
export function usePushToTalk({
  language,
  onText,
  onError,
  onListening,
}: {
  language?: string | null
  onText: (text: string) => void
  onError: (message: string) => void
  /** The microphone opened (true) or closed (false), e.g. for the chat view's orb (live-chat T-1). */
  onListening?: (on: boolean, stream?: MediaStream) => void
}) {
  const [state, setState] = useState<'idle' | 'recording' | 'transcribing'>('idle')
  const rec = useRef<{ mr: MediaRecorder; stream: MediaStream; timer: number; cancelled: boolean } | null>(
    null,
  )

  useEffect(() => () => stop(true), []) // eslint-disable-line react-hooks/exhaustive-deps

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined')
      return onError('This browser cannot record audio. Type instead.')
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      return onError('Microphone access was blocked. Allow it for this site, or type instead.')
    }
    const mr = new MediaRecorder(stream)
    const chunks: Blob[] = []
    const current = { mr, stream, timer: window.setTimeout(() => stop(), MAX_CLIP_MS), cancelled: false }
    rec.current = current
    mr.ondataavailable = (e) => e.data.size && chunks.push(e.data)
    mr.onstop = () => {
      stream.getTracks().forEach((t) => t.stop())
      onListening?.(false)
      if (current.cancelled) return setState('idle')
      setState('transcribing')
      transcribe(new Blob(chunks, { type: mr.mimeType || 'audio/webm' }), language)
        .then((t) => (t.text.trim() ? onText(t.text.trim()) : onError('Didn’t catch that. Try again.')))
        .catch((e) => onError(e instanceof SttError ? e.message : 'Speech-to-text failed. Type instead.'))
        .finally(() => setState('idle'))
    }
    mr.start()
    setState('recording')
    onListening?.(true, stream)
  }

  function stop(cancel = false) {
    const current = rec.current
    if (!current) return
    rec.current = null
    window.clearTimeout(current.timer)
    current.cancelled = cancel
    if (current.mr.state !== 'inactive') current.mr.stop()
  }

  return { state, start, stop }
}
