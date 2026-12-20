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

  it('updates one caller line when Whisper delivers a turn in pieces (demo-stage T-8, AC-16)', () => {
    const s = fold([
      start,
      { type: 'callerLine', text: 'My dog ate chocolate about ten minutes ago.', turn: 1 },
      said(2, 'My dog ate chocolate'),
      said(3, 'My dog ate chocolate about ten'),
      said(4, 'minutes ago.'),
    ])
    const lines = s.messages.filter((m) => m.side === 'caller')
    expect(lines).toHaveLength(1)
    expect(lines[0].text).toBe('My dog ate chocolate about ten minutes ago.')
    expect(lines[0].heardAs).toBeUndefined()
    // The same transcript polled again is not a new piece.
    expect(nextStage(s, { type: 'feed', item: { seq: 3, kind: 'user', text: 'x' } })).toBe(s)
  })

  it('starts a new caller line after the agent has replied (demo-stage T-8, AC-16)', () => {
    const s = fold([start, said(2, 'Hello'), replied(3, 'Hi there'), said(4, 'Hello again')])
    expect(s.messages.filter((m) => m.side === 'caller').map((m) => m.text)).toEqual(['Hello', 'Hello again'])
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

describe('demo stage details, tools and endings (demo-stage T-3)', () => {
  const start: StageInput = { type: 'start', caller }
  const event = (seq: number, e: Record<string, unknown>): StageInput => ({
    type: 'feed',
    item: { seq, kind: 'event', event: e },
  })

  it('collects details from variable_set, in order, the latest value winning (AC-7)', () => {
    const s = fold([
      start,
      event(1, { type: 'variable_set', name: 'pet_name', value: 'Rex' }),
      event(2, { type: 'variable_set', name: 'problem', value: 'ate chocolate' }),
      event(3, { type: 'variable_set', name: 'pet_name', value: 'Max' }),
    ])
    expect(s.details).toEqual([
      { name: 'pet_name', value: 'Max' },
      { name: 'problem', value: 'ate chocolate' },
    ])
  })

  it('never shows a rejected value as a collected detail (AC-7)', () => {
    const s = fold([
      start,
      event(1, { type: 'variable_rejected', name: 'callback', value: '12', reason: 'too short' }),
    ])
    expect(s.details).toEqual([])
  })

  it('shows a tool call pending, then its status and latency (AC-8)', () => {
    const call = event(1, { type: 'tool_call', call_id: 'c1', name: 'slack_post', arguments: { text: 'hi' } })
    const pending = fold([start, call])
    expect(pending.messages[0]).toMatchObject({ kind: 'tool', side: 'agent' })
    expect(pending.messages[0].tool).toMatchObject({ name: 'slack_post', args: { text: 'hi' } })
    expect(pending.messages[0].tool?.status).toBeUndefined()
    const done = fold(
      [event(2, { type: 'tool_result', call_id: 'c1', ok: true, status: 200, latency_ms: 340 })],
      pending,
    )
    expect(done.messages[0].tool).toMatchObject({ ok: true, status: 200, latencyMs: 340 })
  })

  it('gives each tool call its own result and ignores built-ins without a call id (AC-8)', () => {
    const s = fold([
      start,
      event(1, { type: 'tool_call', call_id: 'a', name: 'one', arguments: {} }),
      event(2, { type: 'tool_call', call_id: 'b', name: 'two', arguments: {} }),
      event(3, { type: 'tool_call', name: 'end_session', arguments: {} }),
      event(4, { type: 'tool_result', call_id: 'b', ok: false, status: 500, latency_ms: 9, error: 'boom' }),
    ])
    expect(s.messages).toHaveLength(2)
    expect(s.messages[0].tool?.status).toBeUndefined()
    expect(s.messages[1].tool).toMatchObject({ ok: false, status: 500, error: 'boom' })
  })

  it('shows a knowledge lookup with its query and result count', () => {
    const s = fold([start, event(1, { type: 'knowledge', query: 'opening hours', results: [{}, {}] })])
    expect(s.messages[0]).toMatchObject({
      kind: 'knowledge',
      knowledge: { query: 'opening hours', results: 2 },
    })
  })

  it('keeps the agent outcome when the agent ends the call (AC-3)', () => {
    const s = fold([start, event(9, { type: 'ended', outcome: 'booked' })])
    expect(s.ending).toBe('agent_ended')
    expect(s.outcome).toBe('booked')
  })
})

describe('demo stage step tags (demo-stage T-4)', () => {
  const start: StageInput = { type: 'start', caller }
  const enter = (seq: number, node: string): StageInput => ({
    type: 'feed',
    item: { seq, kind: 'event', event: { type: 'node_enter', node_id: node } },
  })

  it('tags each line with the step active when it was said or heard (AC-10)', () => {
    const s = fold([
      start,
      enter(1, 'greet'),
      replied(2, 'Hello, vet clinic.'),
      said(3, 'My dog ate chocolate.'),
      enter(4, 'triage'),
      replied(5, 'How much did she eat?'),
    ])
    expect(s.messages.map((m) => [m.text, m.nodeId])).toEqual([
      ['Hello, vet clinic.', 'greet'],
      ['My dog ate chocolate.', 'greet'],
      ['How much did she eat?', 'triage'],
    ])
  })

  it('leaves a line before any step untagged, and tags tool and knowledge cards (AC-10)', () => {
    const s = fold([
      start,
      said(1, 'Hi'),
      enter(2, 'triage'),
      {
        type: 'feed',
        item: { seq: 3, kind: 'event', event: { type: 'knowledge', query: 'q', results: [] } },
      },
      {
        type: 'feed',
        item: { seq: 4, kind: 'event', event: { type: 'tool_call', call_id: 'c', name: 't', arguments: {} } },
      },
    ])
    expect(s.messages[0].nodeId).toBeUndefined()
    expect(s.messages[1].nodeId).toBe('triage')
    expect(s.messages[2].nodeId).toBe('triage')
  })
})

describe('demo stage ticker (demo-stage T-5)', () => {
  const start: StageInput = { type: 'start', caller }
  const ev = (seq: number, e: Record<string, unknown>): StageInput => ({
    type: 'feed',
    item: { seq, kind: 'event', event: e },
  })

  it('lists steps, branches, details and tool results in the order they fired (AC-11)', () => {
    const s = fold([
      start,
      ev(1, { type: 'node_enter', node_id: 'greet' }),
      ev(2, { type: 'variable_set', name: 'pet', value: 'Rex' }),
      ev(3, { type: 'edge', edge_id: 'e1', condition: null }),
      ev(4, { type: 'node_enter', node_id: 'triage' }),
      ev(5, { type: 'tool_call', call_id: 'c1', name: 'slack_post', arguments: {} }),
      ev(6, { type: 'tool_result', call_id: 'c1', ok: true, status: 200, latency_ms: 340 }),
    ])
    expect(s.ticker.map((t) => t.kind)).toEqual(['step', 'detail', 'branch', 'step', 'tool'])
    expect(s.ticker.at(-1)).toMatchObject({ name: 'slack_post', status: 200, latencyMs: 340, ok: true })
  })

  it('shows the condition a branch took: LLM text, CEL, else, always (AC-11)', () => {
    const cond = (c: unknown, n: number) => ev(n, { type: 'edge', edge_id: `e${n}`, condition: c })
    const s = fold([
      start,
      cond({ kind: 'llm', text: 'the dog is in danger' }, 1),
      cond({ kind: 'cel', expr: 'urgent == true' }, 2),
      cond({ kind: 'else' }, 3),
      cond(null, 4),
    ])
    expect(s.ticker.map((t) => (t.kind === 'branch' ? t.condition : ''))).toEqual([
      'the dog is in danger',
      'urgent == true',
      'else',
      'always',
    ])
  })

  it('does not repeat an item that is polled twice, and skips rejected details (AC-11)', () => {
    const s = fold([
      start,
      ev(1, { type: 'node_enter', node_id: 'greet' }),
      ev(1, { type: 'node_enter', node_id: 'greet' }),
      ev(2, { type: 'variable_rejected', name: 'cb', value: '1', reason: 'short' }),
    ])
    expect(s.ticker).toHaveLength(1)
  })
})
