import { describe, expect, it } from 'vitest'
import { CONSOLE_POLL_MS, livePollInterval, STAGE_POLL_MS } from './sessions'

describe('live session polling (demo stage T-6, FR-16)', () => {
  it('polls every 2 s for the console and every 500 ms while the stage is open', () => {
    // AC-12 / T-6: the stage polls faster only while open
    expect(livePollInterval(false)).toBe(CONSOLE_POLL_MS)
    expect(CONSOLE_POLL_MS).toBe(2000)
    expect(livePollInterval(true)).toBe(STAGE_POLL_MS)
    expect(STAGE_POLL_MS).toBe(500)
  })
})
