import { describe, expect, it } from 'vitest'
import type { TurnMs, VoiceFeedItem } from '@/api/voice'
import { nextStage, STAGE_IDLE, type CallerCard, type StageInput, type StageState } from './stage'

const caller: CallerCard = {
  name: 'Chocolate emergency',
  voice: 'am_michael',
  kind: 'scripted',
  goal: 'My dog ate chocolate.',
  total: 3,
}
const fold = (inputs: StageInput[], from: StageState = STAGE_IDLE) => inputs.reduce(nextStage, from)
const said = (seq: number, text: string): StageInput => ({
  type: 'feed',
  item: { seq, kind: 'user', text },
})
const replied = (seq: number, text: string): StageInput => ({
  type: 'feed',
  item: { seq, kind: 'agent', text },
})

describe('demo stage reducer (demo-stage T-1)', () => {
  it('starts a call connecting, with the caller card and nothing said (FR-6)', () => {
    const s = fold([{ type: 'start', caller }])
    expect(s.caller).toEqual(caller)
    expect(s.status).toBe('connecting')
    expect(s.messages).toEqual([])
    expect(s.turn).toBe(0)
  })

  it('puts caller and agent lines on their own sides, in order (AC-4)', () => {
    const s = fold([
      { type: 'start', caller },
      replied(1, 'Hello, vet clinic.'),
      said(2, 'My dog ate chocolate.'),
      replied(3, 'How much did she eat?'),
    ])
    expect(s.messages.map((m) => [m.side, m.text])).toEqual([
      ['agent', 'Hello, vet clinic.'],
      ['caller', 'My dog ate chocolate.'],
      ['agent', 'How much did she eat?'],
    ])
  })

  it('shows a stored line once however often it is polled (AC-4)', () => {
    const s = fold([{ type: 'start', caller }, said(2, 'Hi'), said(2, 'Hi')])
    expect(s.messages).toHaveLength(1)
  })

  it('tracks who is speaking and the caller turn count (AC-4)', () => {
    let s = fold([
      { type: 'start', caller },
      { type: 'callerSpeaking', on: true },
    ])
    expect(s.speaking).toEqual({ caller: true, agent: false })
    s = fold(
      [
        { type: 'callerSpeaking', on: false },
        { type: 'agentSpeaking', on: true },
        { type: 'callerLine', text: 'Hi', turn: 2 },
      ],
      s,
    )
    expect(s.speaking).toEqual({ caller: false, agent: true })
    expect(s.turn).toBe(2)
  })

  it('ignores engine events that are not lines or the end', () => {
    const item: VoiceFeedItem = { seq: 4, kind: 'event', event: { type: 'node_enter', node_id: 'n1' } }
    const s = fold([
      { type: 'start', caller },
      { type: 'feed', item },
    ])
    expect(s.messages).toEqual([])
    expect(s.ending).toBeNull()
  })

  it('records how the call ended and silences both sides (AC-4, FR-4)', () => {
    const s = fold([
      { type: 'start', caller },
      { type: 'agentSpeaking', on: true },
      { type: 'finished', reason: 'script_done' },
      { type: 'status', status: 'ended' },
    ])
    expect(s.ending).toBe('script_done')
    expect(s.status).toBe('ended')
    expect(s.speaking).toEqual({ caller: false, agent: false })
  })

  it('keeps the first ending: a later agent end does not overwrite a stop', () => {
    const ended: VoiceFeedItem = { seq: 9, kind: 'event', event: { type: 'ended', outcome: 'done' } }
    const s = fold([
      { type: 'start', caller },
      { type: 'finished', reason: 'stopped' },
      { type: 'feed', item: ended },
    ])
    expect(s.ending).toBe('stopped')
  })

  it('reads the agent ending the call from its ended event', () => {
    const ended: VoiceFeedItem = { seq: 9, kind: 'event', event: { type: 'ended', outcome: 'done' } }
    expect(
      fold([
        { type: 'start', caller },
        { type: 'feed', item: ended },
      ]).ending,
    ).toBe('agent_ended')
  })

  it('resets to idle for the next call', () => {
    expect(fold([{ type: 'start', caller }, said(1, 'x'), { type: 'reset' }])).toEqual(STAGE_IDLE)
  })
})

describe('demo stage message journey (demo-stage T-2)', () => {
  const latency = (seq: number, ms: Partial<TurnMs>): StageInput => ({
    type: 'feed',
    item: { seq, kind: 'latency', text: 'x', ms: { stt: null, llm: null, tts: null, e2e: null, ...ms } },
  })
  const start: StageInput = { type: 'start', caller }

  it('gives an agent reply its turn latency by stage (AC-5)', () => {
    const s = fold([
      start,
      said(2, 'Hi'),
      replied(3, 'How can I help?'),
      latency(4, { stt: 150, llm: 400, tts: 90, e2e: 812 }),
    ])
    expect(s.messages[1].latency).toEqual({ stt: 150, llm: 400, tts: 90, e2e: 812 })
    expect(s.messages[0].latency).toBeUndefined()
  })

  it('leaves a figure that was not timed as null, never zero (AC-5)', () => {
    const s = fold([start, replied(1, 'Hello'), latency(2, { llm: 300, e2e: 700 })])
    expect(s.messages[0].latency).toEqual({ stt: null, llm: 300, tts: null, e2e: 700 })
  })

  it('puts each turn latency on its own reply (AC-5)', () => {
    const s = fold([
      start,
      replied(1, 'Hello'),
      latency(2, { e2e: 500 }),
      said(3, 'Hi'),
      replied(4, 'Bye'),
      latency(5, { e2e: 900 }),
    ])
    expect(s.messages.filter((m) => m.latency).map((m) => m.latency?.e2e)).toEqual([500, 900])
  })

  it('shows what Whisper heard only when it differs from what was said (AC-6)', () => {
    const s = fold([
      start,
      { type: 'callerLine', text: 'My dog ate chocolate.', turn: 1 },
      said(2, 'my dog ate chocolate'),
      { type: 'callerLine', text: 'About ten minutes ago.', turn: 2 },
      said(3, 'About 10 minutes ago'),
    ])
    expect(s.messages[0]).toMatchObject({ text: 'My dog ate chocolate.' })
    expect(s.messages[0].heardAs).toBeUndefined()
    expect(s.messages[1]).toMatchObject({ text: 'About ten minutes ago.', heardAs: 'About 10 minutes ago' })
  })

  it('shows the stored text as said when no line was paired with it (AC-6)', () => {
    const s = fold([start, said(2, 'Hello there')])
    expect(s.messages[0]).toMatchObject({ text: 'Hello there' })
    expect(s.messages[0].heardAs).toBeUndefined()
  })

  it('lights the hops a line passes, in order, and starts again on the next line (FR-7)', () => {
    let s = fold([start, { type: 'callerSpeaking', on: true }])
    expect(s.hops).toEqual(['caller_voice'])
    s = fold([{ type: 'callerSpeaking', on: false }], s)
    expect(s.hops).toEqual(['caller_voice', 'call_audio', 'whisper'])
    s = fold([said(2, 'Hi'), replied(3, 'Hello'), { type: 'agentSpeaking', on: true }], s)
    expect(s.hops).toEqual(['caller_voice', 'call_audio', 'whisper', 'model', 'kokoro', 'agent_voice'])
    s = fold([{ type: 'callerSpeaking', on: true }], s)
    expect(s.hops).toEqual(['caller_voice'])
  })
})
