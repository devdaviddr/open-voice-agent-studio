// T-6 (voice/1.0.0, FR-9): formatting + stats helpers for the Sessions latency view.
// Kept pure so vitest can pin them without a DOM, and so the client p50 mirrors
// the API's nearest-rank definition exactly (services/api routes/sessions.py _p50).

export function formatMs(ms: number | null | undefined): string {
  return ms === null || ms === undefined ? '—' : `${Math.round(ms)} ms`
}

/** Nearest-rank p50 over e2e first-audio latencies; null when there are none. */
export function p50(values: number[]): number | null {
  if (values.length === 0) return null
  return [...values].sort((a, b) => a - b)[(values.length - 1) >> 1]
}

/** One row of the per-turn breakdown; provider durations may be null (e.g. stt_ms
 * in audio-less runs) and must render as '—', never as a fake 0. */
export interface LatencyRow {
  seq: number
  stt_ms?: number | null
  llm_ms?: number | null
  /** The engine's time before the reply's first words (natural-call FR-5). */
  pre_reply_ms?: number | null
  tts_ms?: number | null
  e2e_ms?: number | null
}

/** Compact STT/LLM/TTS breakdown label for one turn, e.g. "stt 150 · llm 200 · tts 50 ms". */
export function turnBreakdown(row: LatencyRow): string {
  const parts: string[] = []
  if (row.stt_ms != null) parts.push(`stt ${Math.round(row.stt_ms)}`)
  if (row.llm_ms != null) parts.push(`llm ${Math.round(row.llm_ms)}`)
  if (row.pre_reply_ms != null) parts.push(`pre-reply ${Math.round(row.pre_reply_ms)}`)
  if (row.tts_ms != null) parts.push(`tts ${Math.round(row.tts_ms)}`)
  return parts.length ? `${parts.join(' · ')} ms` : 'no provider timings'
}
