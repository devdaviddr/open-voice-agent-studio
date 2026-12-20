import { describe, expect, it } from 'vitest'
import { formatMs, p50, turnBreakdown } from './latency'

describe('t6 latency view helpers (FR-9)', () => {
  it('t6 formatMs renders null as an em dash, never 0', () => {
    expect(formatMs(null)).toBe('—')
    expect(formatMs(undefined)).toBe('—')
    expect(formatMs(650)).toBe('650 ms')
    expect(formatMs(1234.4)).toBe('1234 ms')
  })

  it('t6 p50 matches the API nearest-rank rule', () => {
    // Same fixtures as test_t6_latency_view_and_p50_for_voice_session in the API suite.
    expect(p50([400, 900, 650])).toBe(650)
    expect(p50([400])).toBe(400)
    expect(p50([900, 400])).toBe(400) // even count: lower middle
    expect(p50([])).toBeNull()
  })

  it('turnBreakdown shows the time before the reply when the runtime measured it (natural-call FR-5)', () => {
    expect(
      turnBreakdown({ seq: 1, stt_ms: 150, llm_ms: 900, pre_reply_ms: 600, tts_ms: 50, e2e_ms: 1200 }),
    ).toBe('stt 150 · llm 900 · pre-reply 600 · tts 50 ms')
  })

  it('t6 turnBreakdown omits missing provider durations instead of inventing zeros', () => {
    expect(turnBreakdown({ seq: 1, stt_ms: 150, llm_ms: 200, tts_ms: 50, e2e_ms: 400 })).toBe(
      'stt 150 · llm 200 · tts 50 ms',
    )
    expect(turnBreakdown({ seq: 2, stt_ms: null, llm_ms: 400, tts_ms: 70, e2e_ms: 650 })).toBe(
      'llm 400 · tts 70 ms',
    )
    expect(turnBreakdown({ seq: 3, stt_ms: null, llm_ms: null, tts_ms: null, e2e_ms: null })).toBe(
      'no provider timings',
    )
  })
})
