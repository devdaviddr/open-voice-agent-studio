import { queryOptions } from '@tanstack/react-query'

/** Read-aloud (MVP FR-19): synthesise speech with Kokoro through the API. */
export async function synthesize(
  text: string,
  voice: { voice_id: string; speed: number },
  signal?: AbortSignal,
): Promise<Blob> {
  const res = await fetch('/api/v1/tts', {
    signal,
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ text, voice: voice.voice_id, speed: voice.speed }),
  })
  if (!res.ok) throw new Error(`Text-to-speech failed (${res.status})`)
  return res.blob()
}

export type VoiceList = { default: string; voices: string[] }

/** The installed Kokoro voices, through the API proxy (MVP FR-19). */
export const voicesQuery = queryOptions({
  queryKey: ['voices'],
  queryFn: async (): Promise<VoiceList> => {
    const res = await fetch('/api/v1/voices')
    if (!res.ok) throw new Error('Voices unavailable')
    return res.json()
  },
  staleTime: Infinity,
})
