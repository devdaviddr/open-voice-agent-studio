import { describe, expect, it } from 'vitest'
import type { VoiceFeedItem } from '@/api/voice'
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
        { type: 'callerLine', turn: 2 },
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
