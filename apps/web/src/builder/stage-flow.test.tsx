import { afterEach, beforeAll, describe, expect, it } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useCall } from './call-store'
import { DemoStage } from './stage-view'
import { nextStage, STAGE_IDLE, type StageInput } from './stage'
import { useBuilder } from './store'
import { IDLE } from './activity'

const caller = {
  name: 'Chocolate emergency',
  voice: 'am_michael',
  kind: 'scripted' as const,
  goal: 'My dog ate chocolate.',
  total: 3,
}
const enter = (seq: number, node: string): StageInput => ({
  type: 'feed',
  item: { seq, kind: 'event', event: { type: 'node_enter', node_id: node } },
})
const node = (id: string, label: string, x: number) =>
  ({ id, type: 'agent_step', position: { x, y: 0 }, data: { label } }) as never

beforeAll(() => {
  // React Flow measures its container; jsdom has no ResizeObserver.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
})

function seed(layout: 'side' | 'flow') {
  const inputs: StageInput[] = [
    { type: 'start', caller },
    { type: 'status', status: 'live' },
    enter(1, 'greet'),
    { type: 'feed', item: { seq: 2, kind: 'agent', text: 'Hello, vet clinic.' } },
    { type: 'feed', item: { seq: 3, kind: 'user', text: 'My dog ate chocolate.' } },
    enter(4, 'triage'),
    { type: 'feed', item: { seq: 5, kind: 'agent', text: 'How much did she eat?' } },
  ]
  useBuilder.setState({
    nodes: [node('greet', 'Greeting', 0), node('triage', 'Triage', 300)],
    edges: [],
    activity: { ...IDLE, nodeId: 'triage', phase: 'thinking', visitedNodes: ['greet', 'triage'] },
  })
  useCall.setState({ stage: inputs.reduce(nextStage, STAGE_IDLE), stageOpen: true, layout })
}

afterEach(() => {
  useCall.setState({ stage: STAGE_IDLE, stageOpen: false, layout: 'side', highlight: null })
  useBuilder.setState({ nodes: [], edges: [], activity: IDLE })
})

describe('DemoStage flow layout (demo-stage T-4)', () => {
  it('shows the call with each line tagged by its step beside the flow (AC-10)', () => {
    seed('flow')
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const lines = screen.getByLabelText('Conversation').querySelectorAll('li[data-step]')
    expect([...lines].map((l) => l.getAttribute('data-step'))).toEqual(['greet', 'greet', 'triage'])
    expect(screen.getAllByTestId('line-step').map((e) => e.textContent)).toEqual([
      'Greeting',
      'Greeting',
      'Triage',
    ])
    expect(screen.getByRole('group', { name: 'Agent flow' })).toBeTruthy()
  })

  it('gives both speakers a ring, waveform and speaking state, and the hops their ms (demo-stage T-8, AC-14)', () => {
    seed('flow')
    useCall.setState({
      stage: [
        ...[{ type: 'callerSpeaking', on: true } as StageInput],
        {
          type: 'feed',
          item: { seq: 6, kind: 'latency', text: '', ms: { stt: 120, llm: 800, tts: 300, e2e: 1300 } },
        } as StageInput,
      ].reduce(nextStage, useCall.getState().stage),
    })
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByRole('img', { name: `${caller.name} is speaking` })).toBeTruthy()
    expect(screen.getByRole('img', { name: 'Vet is quiet' })).toBeTruthy()
    expect(screen.getAllByTestId('waveform')).toHaveLength(2)
    expect(screen.getByTestId('hop-ms-model').textContent).not.toBe('')
    // The call column uses the same bubbles as side by side.
    expect(screen.getByText('Hello, vet clinic.').closest('li')?.getAttribute('data-side')).toBe('agent')
  })

  it('keeps the active step and the path marked after the call ends (demo-stage T-8, AC-15)', () => {
    seed('flow')
    // The console clears its activity when a call ends; the stage's own record stays.
    useBuilder.setState({ activity: IDLE })
    useCall.setState({
      stage: nextStage(useCall.getState().stage, { type: 'finished', reason: 'agent_ended' }),
    })
    const { container } = render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(container.ownerDocument.querySelector('[data-current]')).toBeTruthy()
    expect(container.ownerDocument.querySelector('[data-visited]')).toBeTruthy()
  })

  it('draws the flow without sticky notes (demo-stage T-8, AC-15)', () => {
    seed('flow')
    useBuilder.setState({
      nodes: [
        node('greet', 'Greeting', 0),
        node('triage', 'Triage', 300),
        { id: 'n1', type: 'note', position: { x: 0, y: 200 }, data: { text: 'A sticky note' } } as never,
      ],
    })
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.queryByText('A sticky note')).toBeNull()
  })

  it('highlights a line’s step while it is pointed at (AC-10)', () => {
    seed('flow')
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const first = screen.getByText('Hello, vet clinic.').closest('li')!
    fireEvent.mouseEnter(first)
    expect(useCall.getState().highlight).toBe('greet')
    fireEvent.mouseLeave(first)
    expect(useCall.getState().highlight).toBeNull()
  })

  it('switches layouts with the buttons and keys 1 and 2, keeping the call (AC-9)', () => {
    seed('side')
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.queryByRole('group', { name: 'Agent flow' })).toBeNull()
    const before = useCall.getState().stage
    fireEvent.keyDown(window, { key: '2' })
    expect(screen.getByRole('group', { name: 'Agent flow' })).toBeTruthy()
    fireEvent.keyDown(window, { key: '1' })
    expect(screen.queryByRole('group', { name: 'Agent flow' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Flow (2)' }))
    expect(screen.getByRole('group', { name: 'Agent flow' })).toBeTruthy()
    // Layout is the only thing that moved: transcript, status and activity are as they were.
    expect(useCall.getState().stage).toBe(before)
    expect(useBuilder.getState().activity.nodeId).toBe('triage')
    expect(screen.getByText('How much did she eat?')).toBeTruthy()
  })

  it('lets following be turned off to see the whole flow', () => {
    seed('flow')
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const follow = screen.getByRole('button', { name: 'Follow the active step' })
    expect(follow.getAttribute('aria-pressed')).toBe('true')
    act(() => follow.click())
    expect(follow.getAttribute('aria-pressed')).toBe('false')
  })
})

describe('DemoStage step ticker (demo-stage T-5)', () => {
  it('lists the items under the flow with the newest marked, a branch showing its condition (AC-11)', () => {
    seed('flow')
    act(() => {
      useCall.getState().dispatch({
        type: 'feed',
        item: {
          seq: 6,
          kind: 'event',
          event: { type: 'edge', edge_id: 'e1', condition: { kind: 'llm', text: 'dog in danger' } },
        },
      })
      useCall.getState().dispatch({
        type: 'feed',
        item: { seq: 7, kind: 'event', event: { type: 'node_enter', node_id: 'triage' } },
      })
    })
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const items = screen.getByLabelText('Step ticker').querySelectorAll('li')
    expect([...items].map((i) => i.textContent)).toEqual([
      '→ Greeting',
      '→ Triage',
      'branch: dog in danger',
      '→ Triage',
    ])
    expect(items[3].getAttribute('aria-current')).toBe('true')
    expect(items[0].getAttribute('aria-current')).toBeNull()
  })
})
