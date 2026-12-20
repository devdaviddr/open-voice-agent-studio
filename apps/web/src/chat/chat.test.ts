import { describe, expect, it } from 'vitest'
import { initialChat, nextChat, type ChatInput, type ChatState } from './chat'

/** Folds a run of inputs, starting from a fresh state unless the test hands one in. */
function run(inputs: ChatInput[], start: ChatState = initialChat()): ChatState {
  return inputs.reduce((state, input) => nextChat(state, input), start)
}

const ev = (event: Record<string, unknown> & { type: string }): ChatInput => ({ type: 'event', event })

describe('chat reducer', () => {
  it('starts idle and empty (live-chat AC-1)', () => {
    const s = initialChat()
    expect(s).toEqual({
      orb: 'ready',
      level: 0,
      speakReplies: true,
      lines: [],
      stepId: null,
      cards: [],
      ended: false,
      nextId: 1,
    })
    expect(initialChat(false).speakReplies).toBe(false)
  })

  it('streams tokens into one agent line, then settles on the full reply (live-chat AC-3)', () => {
    const s = run([
      ev({ type: 'user_message', text: 'What do you sell?' }),
      ev({ type: 'token', text: 'We ' }),
      ev({ type: 'token', text: 'sell ' }),
      ev({ type: 'token', text: 'widgets.' }),
      ev({ type: 'assistant_message', text: 'We sell widgets.' }),
    ])
    expect(s.lines).toHaveLength(2)
    expect(s.lines[0]).toEqual({ id: 1, who: 'you', text: 'What do you sell?', streaming: false })
    expect(s.lines[1]).toEqual({ id: 2, who: 'agent', text: 'We sell widgets.', streaming: false })
    // The streamed line was reused, so no id was burned.
    expect(s.nextId).toBe(3)
  })

  it('starts a new agent line when the previous one is already finished (live-chat AC-3)', () => {
    const s = run([
      ev({ type: 'assistant_message', text: 'First answer.' }),
      ev({ type: 'token', text: 'Second ' }),
      ev({ type: 'token', text: 'answer.' }),
    ])
    expect(s.lines.map((l) => l.streaming)).toEqual([false, true])
    expect(s.lines[1].text).toBe('Second answer.')
    expect(s.nextId).toBe(3)
  })

  it('appends a line when the whole reply arrives without tokens (live-chat AC-3)', () => {
    const s = run([ev({ type: 'assistant_message', text: 'Hello there.' })])
    expect(s.lines).toEqual([{ id: 1, who: 'agent', text: 'Hello there.', streaming: false }])
    expect(s.nextId).toBe(2)
  })

  it('walks the orb through listening, thinking, speaking and back to ready (live-chat AC-6)', () => {
    const s = run([
      ev({ type: 'user_message', text: 'hi' }),
      { type: 'mic', on: true },
      { type: 'mic', on: false },
      ev({ type: 'user_message', text: 'my name is Ada' }),
      ev({ type: 'assistant_message', text: 'Nice to meet you, Ada.' }),
      { type: 'audio', playing: true },
      { type: 'audio', playing: false },
    ])
    const orbs = [
      nextChat(initialChat(), { type: 'mic', on: true }).orb,
      nextChat({ ...initialChat(), orb: 'listening' }, { type: 'mic', on: false }).orb,
      nextChat(initialChat(), ev({ type: 'user_message', text: 'hi' })).orb,
      nextChat({ ...initialChat(), orb: 'thinking' }, ev({ type: 'assistant_message', text: 'ok' })).orb,
      nextChat(initialChat(), { type: 'audio', playing: true }).orb,
      nextChat({ ...initialChat(), orb: 'speaking', level: 0.6 }, { type: 'audio', playing: false }).orb,
    ]
    expect(orbs).toEqual(['listening', 'thinking', 'thinking', 'thinking', 'speaking', 'ready'])
    expect(s.orb).toBe('ready')
    expect(s.level).toBe(0)
    // Sending a turn is thinking, and a reply already playing is not knocked off speaking.
    expect(nextChat(initialChat(), { type: 'sent' }).orb).toBe('thinking')
    expect(
      nextChat({ ...initialChat(), orb: 'speaking' }, ev({ type: 'assistant_message', text: 'ok' })).orb,
    ).toBe('speaking')
    // Silence while the user is talking keeps the orb listening.
    expect(
      nextChat({ ...initialChat(), orb: 'listening', level: 0.4 }, { type: 'audio', playing: false }).orb,
    ).toBe('listening')
  })

  it('goes back to ready after a reply when read-aloud is off (live-chat AC-6)', () => {
    const s = run([
      { type: 'speak', on: false },
      ev({ type: 'user_message', text: 'hi' }),
      ev({ type: 'assistant_message', text: 'ok' }),
    ])
    expect(s.speakReplies).toBe(false)
    expect(s.orb).toBe('ready')
    expect(nextChat(initialChat(false), ev({ type: 'assistant_message', text: 'ok' })).orb).toBe('ready')
    expect(run([{ type: 'speak', on: true }]).speakReplies).toBe(true)
  })

  it('clamps the audio level to 0..1 and ignores nonsense (live-chat AC-7)', () => {
    expect(run([{ type: 'level', value: 1.7 }]).level).toBe(1)
    expect(run([{ type: 'level', value: -2 }]).level).toBe(0)
    expect(run([{ type: 'level', value: Number.NaN }]).level).toBe(0)
    expect(run([{ type: 'level', value: 0.35 }]).level).toBe(0.35)
    const s = run([
      { type: 'mic', on: true },
      { type: 'level', value: 0.9 },
    ])
    expect(s.orb).toBe('listening') // level changes nothing else
    expect(s.cards).toEqual([])
  })

  it('keeps one details card with variables updated in place (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'variable_set', name: 'name', value: 'Ada' }),
      ev({ type: 'variable_set', name: 'species', value: 'cat' }),
      ev({ type: 'variable_set', name: 'name', value: 'Ada Lovelace' }),
    ])
    expect(s.cards).toHaveLength(1)
    expect(s.cards[0]).toEqual({
      id: 1,
      kind: 'details',
      items: [
        { name: 'name', value: 'Ada Lovelace' },
        { name: 'species', value: 'cat' },
      ],
    })
    expect(s.nextId).toBe(2)
  })

  it('prints booleans, numbers and nulls as yes/no/text in the details card (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'variable_set', name: 'consent', value: true }),
      ev({ type: 'variable_set', name: 'age', value: 34 }),
      ev({ type: 'variable_set', name: 'note', value: null }),
      ev({ type: 'variable_set', name: 'consent', value: false }),
    ])
    expect(s.cards).toHaveLength(1)
    expect(s.cards[0].kind === 'details' ? s.cards[0].items : []).toEqual([
      { name: 'consent', value: 'no' },
      { name: 'age', value: '34' },
      { name: 'note', value: '' },
    ])
  })

  it('tracks a tool call from running to done (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'tool_call', call_id: 'c1', name: 'search_orders' }),
      ev({
        type: 'tool_result',
        call_id: 'c1',
        name: 'search_orders',
        ok: true,
        status: 'ok',
        result: '3 orders found',
      }),
    ])
    expect(s.cards).toHaveLength(1)
    expect(s.cards[0]).toEqual({
      id: 1,
      kind: 'tool',
      callId: 'c1',
      name: 'search_orders',
      status: 'done',
      summary: '3 orders found',
    })
    expect(s.nextId).toBe(2)
  })

  it('marks a failed tool as failed with the error as summary (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'tool_call', call_id: 'c2', name: 'send_email' }),
      ev({
        type: 'tool_result',
        call_id: 'c2',
        name: 'send_email',
        ok: false,
        status: 'error',
        error: 'rate limited',
      }),
    ])
    const card = s.cards[0]
    expect(card.kind === 'tool' ? [card.status, card.summary] : []).toEqual(['failed', 'rate limited'])
    // No error text: fall back to the status.
    const fallback = run([
      ev({ type: 'tool_call', call_id: 'c3', name: 'lookup' }),
      ev({ type: 'tool_result', call_id: 'c3', name: 'lookup', ok: false, status: 'timeout' }),
    ])
    expect(fallback.cards[0].kind === 'tool' ? fallback.cards[0].summary : '').toBe('timeout')
    // A non-string result is JSON.
    const json = run([
      ev({ type: 'tool_call', call_id: 'c4', name: 'lookup' }),
      ev({ type: 'tool_result', call_id: 'c4', name: 'lookup', ok: true, status: 'ok', result: { hits: 2 } }),
    ])
    expect(json.cards[0].kind === 'tool' ? json.cards[0].summary : '').toBe('{"hits":2}')
  })

  it('cuts a long tool summary to 80 characters with an ellipsis (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'tool_call', call_id: 'c5', name: 'read_file' }),
      ev({
        type: 'tool_result',
        call_id: 'c5',
        name: 'read_file',
        ok: true,
        status: 'ok',
        result: 'a'.repeat(100),
      }),
    ])
    const summary = s.cards[0].kind === 'tool' ? s.cards[0].summary : ''
    expect(summary).toBe(`${'a'.repeat(80)}…`)
    expect(summary).toHaveLength(81)
    const trimmed = run([
      ev({ type: 'tool_call', call_id: 'c6', name: 'read_file' }),
      ev({
        type: 'tool_result',
        call_id: 'c6',
        name: 'read_file',
        ok: true,
        status: 'ok',
        result: `   ${'b'.repeat(80)}   `,
      }),
    ])
    expect(trimmed.cards[0].kind === 'tool' ? trimmed.cards[0].summary : '').toBe('b'.repeat(80))
  })

  it('ignores built-in tool calls and results that carry no call_id (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'tool_call', name: 'web_search' }),
      ev({ type: 'tool_call', call_id: 'c7', name: 'search_orders' }),
      ev({
        type: 'tool_result',
        call_id: 'c7',
        name: 'search_orders',
        ok: true,
        status: 'ok',
        result: 'done',
      }),
      ev({ type: 'tool_result', name: 'web_search', ok: false, status: 'error' }),
      // A result for a call the panel never saw changes nothing.
      ev({ type: 'tool_result', call_id: 'nope', name: 'thing', ok: true, status: 'ok', result: 'x' }),
    ])
    expect(s.cards).toHaveLength(1)
    expect(s.cards[0].kind === 'tool' ? s.cards[0].callId : '').toBe('c7')
    expect(s.nextId).toBe(2)
  })

  it('puts the newest panel card at index 0 (side-panel AC-8)', () => {
    const s = run([
      ev({ type: 'variable_set', name: 'city', value: 'Lisbon' }),
      ev({ type: 'tool_call', call_id: 'c8', name: 'check_stock' }),
    ])
    expect(s.cards.map((c) => c.kind)).toEqual(['tool', 'details'])
    const after = run([
      ev({ type: 'variable_set', name: 'city', value: 'Lisbon' }),
      ev({ type: 'tool_call', call_id: 'c8', name: 'check_stock' }),
      ev({ type: 'variable_set', name: 'country', value: 'Portugal' }),
    ])
    expect(after.cards.map((c) => c.kind)).toEqual(['details', 'tool'])
    expect(after.cards[0].kind === 'details' ? after.cards[0].items : []).toEqual([
      { name: 'city', value: 'Lisbon' },
      { name: 'country', value: 'Portugal' },
    ])
    // A finished tool jumps back to the front too.
    const settled = run([
      ev({ type: 'variable_set', name: 'city', value: 'Lisbon' }),
      ev({ type: 'tool_call', call_id: 'c8', name: 'check_stock' }),
      ev({ type: 'variable_set', name: 'country', value: 'Portugal' }),
      ev({
        type: 'tool_result',
        call_id: 'c8',
        name: 'check_stock',
        ok: true,
        status: 'ok',
        result: 'in stock',
      }),
    ])
    expect(settled.cards.map((c) => c.kind)).toEqual(['tool', 'details'])
    expect(settled.cards[0].kind === 'tool' ? settled.cards[0].summary : '').toBe('in stock')
  })

  it('lists the sources of a knowledge search once, in order (side-panel AC-8)', () => {
    const s = run([
      ev({
        type: 'knowledge',
        query: 'returns policy',
        results: [
          { source: 'policy.pdf', source_id: '1', text: '30 days', score: 0.9 },
          { source: 'policy.pdf', source_id: '2', text: 'free shipping', score: 0.8 },
          { source: 'faq.md', source_id: '3', text: 'how do I return?', score: 0.6 },
        ],
      }),
    ])
    expect(s.cards).toEqual([
      { id: 1, kind: 'knowledge', query: 'returns policy', sources: ['policy.pdf', 'faq.md'] },
    ])
    expect(run([ev({ type: 'knowledge', query: 'nothing', results: [] })]).cards).toEqual([])
    expect(run([ev({ type: 'knowledge', query: 'nothing' })]).cards).toEqual([])
    expect(run([ev({ type: 'knowledge', query: 'x', results: [{ text: 'no source' }] })]).cards).toEqual([])
  })

  it('shows a choices card and ignores a card of an unknown kind (agent-cards AC-9)', () => {
    const s = run([
      ev({ type: 'card', card: { kind: 'choices', title: 'Pick one', options: ['Red', 'Blue', 3] } }),
    ])
    expect(s.cards).toEqual([
      { id: 1, kind: 'shown', card: { kind: 'choices', title: 'Pick one', options: ['Red', 'Blue'] } },
    ])
    expect(run([ev({ type: 'card', card: { kind: 'html', title: 'raw', html: '<b>x</b>' } })]).cards).toEqual(
      [],
    )
    expect(run([ev({ type: 'card', card: { kind: 'notice' } })]).cards).toEqual([])
    expect(run([ev({ type: 'card' })]).cards).toEqual([])
    const other = run([
      ev({
        type: 'card',
        card: {
          kind: 'summary',
          title: 'Your trip',
          fields: [
            { label: 'Date', value: '2026-01-04' },
            { label: 'Guests', value: 2 },
          ],
        },
      }),
      ev({ type: 'card', card: { kind: 'list', title: 'Next steps', items: ['send docs', 7] } }),
      ev({ type: 'card', card: { kind: 'notice', title: 'Heads up', text: 'Office closed Monday' } }),
    ])
    expect(other.cards.map((c) => (c.kind === 'shown' ? c.card.kind : c.kind))).toEqual([
      'notice',
      'list',
      'summary',
    ])
    expect(other.cards[0].kind === 'shown' ? other.cards[0].card : null).toEqual({
      kind: 'notice',
      title: 'Heads up',
      text: 'Office closed Monday',
    })
  })

  it('records the step the conversation moved to (live-chat AC-4)', () => {
    const s = run([
      ev({ type: 'node_enter', node_id: 'greeting' }),
      ev({ type: 'node_enter', node_id: 'intake' }),
    ])
    expect(s.stepId).toBe('intake')
    expect(run([ev({ type: 'node_enter' })]).stepId).toBeNull()
    expect(run([ev({ type: 'node_enter', node_id: 7 })]).stepId).toBe('7')
  })

  it('ends the session and quiets the orb (live-chat AC-5)', () => {
    const s = run(
      [{ type: 'mic', on: true }, { type: 'level', value: 0.8 }, ev({ type: 'ended', outcome: 'completed' })],
      initialChat(),
    )
    expect(s.ended).toBe(true)
    expect(s.orb).toBe('ready')
    expect(s.level).toBe(0)
  })

  it('resets to a clean state but keeps the read-aloud choice (live-chat AC-5)', () => {
    const s = run([
      { type: 'speak', on: false },
      ev({ type: 'user_message', text: 'hi' }),
      ev({ type: 'assistant_message', text: 'hello' }),
      ev({ type: 'variable_set', name: 'name', value: 'Ada' }),
      ev({ type: 'node_enter', node_id: 'intake' }),
      { type: 'reset' },
    ])
    expect(s).toEqual(initialChat(false))
    expect(nextChat(initialChat(true), { type: 'reset' }).speakReplies).toBe(true)
  })

  it('returns the very same state object for anything it does not know (live-chat AC-2)', () => {
    const s = run([{ type: 'mic', on: true }])
    expect(nextChat(s, ev({ type: 'heartbeat', ts: 12 }))).toBe(s)
    expect(nextChat(s, ev({ type: 'user_message' }))).toBe(s)
    expect(nextChat(s, ev({ type: 'variable_set' }))).toBe(s)
  })

  it('never mutates the state it was given (live-chat AC-2)', () => {
    const before = initialChat()
    const after = nextChat(before, ev({ type: 'user_message', text: 'hi' }))
    expect(before.lines).toEqual([])
    expect(before.nextId).toBe(1)
    expect(after).not.toBe(before)
    expect(after.lines).toHaveLength(1)
    const withCards = nextChat(after, ev({ type: 'tool_call', call_id: 'c9', name: 'thing' }))
    expect(after.cards).toEqual([])
    expect(withCards.cards).toHaveLength(1)
  })

  it('numbers ids as it goes and ids the details card once (live-chat AC-2)', () => {
    const s = run([
      ev({ type: 'user_message', text: 'one' }),
      ev({ type: 'token', text: 'two' }),
      ev({ type: 'variable_set', name: 'a', value: 1 }),
      ev({ type: 'tool_call', call_id: 'c10', name: 't' }),
    ])
    expect(s.lines.map((l) => l.id)).toEqual([1, 2])
    expect(s.cards.map((c) => c.id)).toEqual([4, 3])
    expect(s.nextId).toBe(5)
  })
})

describe('notes', () => {
  it('adds a note line of the view’s own, e.g. where a call starts (live-chat FR-6)', () => {
    const s = nextChat(initialChat(), { type: 'note', text: 'Call started' })
    expect(s.lines).toEqual([{ id: 1, who: 'note', text: 'Call started', streaming: false }])
  })
})
