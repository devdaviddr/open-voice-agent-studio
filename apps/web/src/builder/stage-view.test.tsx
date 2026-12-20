import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useCall } from './call-store'
import { DemoStage, endingLine } from './stage-view'
import { useBuilder } from './store'
import { IDLE } from './activity'
import { nextStage, STAGE_IDLE, type StageInput } from './stage'

const caller = {
  name: 'Chocolate emergency',
  voice: 'am_michael',
  kind: 'scripted' as const,
  goal: 'My dog ate chocolate.',
  total: 3,
}
const seed = (inputs: StageInput[]) =>
  useCall.setState({ stage: inputs.reduce(nextStage, STAGE_IDLE), stageOpen: true })

afterEach(() => useCall.setState({ stage: STAGE_IDLE, stageOpen: false, stopCall: null }))

describe('DemoStage side by side (demo-stage T-1)', () => {
  it('shows both sides and each line on its own side (AC-1, AC-4)', () => {
    seed([
      { type: 'start', caller },
      { type: 'status', status: 'live' },
      { type: 'feed', item: { seq: 1, kind: 'agent', text: 'Hello, vet clinic.' } },
      { type: 'feed', item: { seq: 2, kind: 'user', text: 'My dog ate chocolate.' } },
      { type: 'callerLine', text: 'My dog ate chocolate.', turn: 1 },
    ])
    render(<DemoStage agentName="Vet receptionist" agentVoice="af_heart" />)
    expect(screen.getByRole('region', { name: 'Demo stage' })).toBeTruthy()
    expect(screen.getByText('Vet receptionist')).toBeTruthy()
    expect(screen.getByText('Voice: am_michael')).toBeTruthy()
    expect(screen.getByText('Turn 1 of 3')).toBeTruthy()
    expect(screen.getByText('Hello, vet clinic.').getAttribute('data-side')).toBe('agent')
    expect(screen.getAllByText('My dog ate chocolate.')[0].closest('li')?.getAttribute('data-side')).toBe(
      'caller',
    )
  })

  it('marks the speaking side only (FR-6)', () => {
    seed([
      { type: 'start', caller },
      { type: 'agentSpeaking', on: true },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByRole('img', { name: 'Vet is speaking' })).toBeTruthy()
    expect(screen.getByRole('img', { name: 'Chocolate emergency is quiet' })).toBeTruthy()
  })

  it('Esc closes the stage and leaves the call alone (AC-1)', () => {
    const stop = vi.fn()
    seed([
      { type: 'start', caller },
      { type: 'status', status: 'live' },
    ])
    useCall.setState({ stopCall: stop })
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(useCall.getState().stageOpen).toBe(false)
    expect(stop).not.toHaveBeenCalled()
    expect(useCall.getState().stage.status).toBe('live')
  })

  it('Stop on the stage ends the call (AC-2)', () => {
    const stop = vi.fn()
    seed([
      { type: 'start', caller },
      { type: 'status', status: 'live' },
    ])
    useCall.setState({ stopCall: stop })
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    fireEvent.click(screen.getByRole('button', { name: 'Stop the call' }))
    expect(stop).toHaveBeenCalledOnce()
  })

  it('F asks for full screen (FR-2)', () => {
    const request = vi.fn(() => Promise.resolve())
    seed([{ type: 'start', caller }])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const el = screen.getByRole('region', { name: 'Demo stage' })
    el.requestFullscreen = request
    fireEvent.keyDown(window, { key: 'f' })
    expect(request).toHaveBeenCalledOnce()
  })

  it('says how the call ended and drops Stop (FR-4)', () => {
    seed([
      { type: 'start', caller },
      { type: 'finished', reason: 'script_done' },
      { type: 'status', status: 'ended' },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByText('The caller hung up after its last line.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Stop the call' })).toBeNull()
  })

  it('renders nothing while closed', () => {
    seed([{ type: 'start', caller }])
    act(() => useCall.getState().closeStage())
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.queryByRole('region', { name: 'Demo stage' })).toBeNull()
  })
})

describe('DemoStage message journey (demo-stage T-2)', () => {
  it('shows an agent reply latency with a blank figure for an untimed stage (AC-5)', () => {
    seed([
      { type: 'start', caller },
      { type: 'feed', item: { seq: 1, kind: 'agent', text: 'Hello.' } },
      {
        type: 'feed',
        item: { seq: 2, kind: 'latency', text: 'x', ms: { stt: null, llm: 400, tts: 90, e2e: 812 } },
      },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const chips = screen.getByLabelText('Turn latency')
    expect(chips.querySelector('[data-stage="Model"]')?.textContent).toContain('400 ms')
    expect(chips.querySelector('[data-stage="Whisper"]')?.textContent?.trim()).toBe('Whisper')
    expect(chips.textContent).not.toContain('0 ms ')
  })

  it('shows heard-as only for a differing line, and lights the hops passed (AC-6, FR-7)', () => {
    seed([
      { type: 'start', caller },
      { type: 'callerLine', text: 'About ten minutes ago.', turn: 1 },
      { type: 'feed', item: { seq: 2, kind: 'user', text: 'About 10 minutes ago' } },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByTestId('heard-as').textContent).toBe('About 10 minutes ago')
    const lit = screen.getAllByText(/^(Whisper|Model)$/).map((e) => e.getAttribute('data-lit'))
    expect(lit).toContain('true')
  })
})

describe('DemoStage agent card, tools and endings (demo-stage T-3)', () => {
  afterEach(() => useBuilder.setState({ activity: IDLE, nodes: [] }))

  it('shows the step and phase the canvas badge shows (FR-9)', () => {
    useBuilder.setState({
      nodes: [
        { id: 'n1', type: 'conversation', position: { x: 0, y: 0 }, data: { label: 'Triage' } },
      ] as never,
      activity: { ...IDLE, nodeId: 'n1', phase: 'thinking' },
    })
    seed([{ type: 'start', caller }])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByTestId('agent-step').textContent).toBe('Triage')
    expect(screen.getByTestId('agent-phase').textContent).toBe('thinking')
  })

  it('keeps showing the last step once the call has ended and the badge has cleared (FR-9)', () => {
    useBuilder.setState({
      nodes: [
        { id: 'n1', type: 'conversation', position: { x: 0, y: 0 }, data: { label: 'Triage' } },
      ] as never,
      activity: IDLE,
    })
    seed([
      { type: 'start', caller },
      { type: 'feed', item: { seq: 1, kind: 'event', event: { type: 'node_enter', node_id: 'n1' } } },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByTestId('agent-step').textContent).toBe('Triage')
  })

  it('shows what the agent collected, and not a rejected value (AC-7)', () => {
    seed([
      { type: 'start', caller },
      {
        type: 'feed',
        item: { seq: 1, kind: 'event', event: { type: 'variable_set', name: 'pet_name', value: 'Rex' } },
      },
      {
        type: 'feed',
        item: {
          seq: 2,
          kind: 'event',
          event: { type: 'variable_rejected', name: 'callback', value: '12', reason: 'short' },
        },
      },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const list = screen.getByLabelText('Collected details')
    expect(list.textContent).toContain('pet_name')
    expect(list.textContent).toContain('Rex')
    expect(list.textContent).not.toContain('callback')
  })

  it('shows a tool card going from calling to status and latency (AC-8)', () => {
    const call: StageInput = {
      type: 'feed',
      item: {
        seq: 1,
        kind: 'event',
        event: { type: 'tool_call', call_id: 'c1', name: 'slack_post', arguments: { text: 'Emergency' } },
      },
    }
    seed([{ type: 'start', caller }, call])
    const { rerender } = render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByLabelText('Calling')).toBeTruthy()
    expect(screen.getByText(/text: Emergency/)).toBeTruthy()
    act(() =>
      useCall.getState().dispatch({
        type: 'feed',
        item: {
          seq: 2,
          kind: 'event',
          event: { type: 'tool_result', call_id: 'c1', ok: true, status: 200, latency_ms: 340 },
        },
      }),
    )
    rerender(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByTestId('tool-state').textContent).toBe('200 · 340 ms')
  })

  it('shows a knowledge lookup with its result count', () => {
    seed([
      { type: 'start', caller },
      {
        type: 'feed',
        item: { seq: 1, kind: 'event', event: { type: 'knowledge', query: 'hours', results: [{}, {}, {}] } },
      },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByText(/Knowledge “hours”: 3 results/)).toBeTruthy()
  })

  it('gives each of the four endings its own line (AC-3)', () => {
    const lines = [
      endingLine('script_done'),
      endingLine('turn_limit'),
      endingLine('agent_ended', 'booked'),
      endingLine('stopped'),
      endingLine('failed'),
    ]
    expect(new Set(lines).size).toBe(5)
    expect(endingLine('agent_ended', 'booked')).toContain('booked')
  })

  it('shows the agent ending with its outcome', () => {
    seed([
      { type: 'start', caller },
      { type: 'feed', item: { seq: 9, kind: 'event', event: { type: 'ended', outcome: 'booked' } } },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByText('The agent ended the call (booked).')).toBeTruthy()
  })
})

describe('DemoStage mockup polish', () => {
  it('shows ms per hop from the latest reply, blank for a hop that was not timed (AC-5)', () => {
    seed([
      { type: 'start', caller },
      { type: 'feed', item: { seq: 1, kind: 'agent', text: 'Hello.' } },
      {
        type: 'feed',
        item: { seq: 2, kind: 'latency', text: 'x', ms: { stt: null, llm: 400, tts: 90, e2e: 812 } },
      },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    expect(screen.getByTestId('hop-ms-model').textContent).toBe('400 ms')
    expect(screen.getByTestId('hop-ms-kokoro').textContent).toBe('90 ms')
    expect(screen.getByTestId('hop-ms-whisper').textContent).toBe('')
    expect(screen.getByTestId('hop-ms-caller_voice').textContent).toBe('')
  })

  it('shows a waveform under the side that is speaking only (FR-6)', () => {
    seed([
      { type: 'start', caller },
      { type: 'callerSpeaking', on: true },
    ])
    render(<DemoStage agentName="Vet" agentVoice="af_heart" />)
    const states = screen.getAllByTestId('waveform').map((w) => w.getAttribute('data-active'))
    expect(states).toEqual(['true', 'false'])
  })
})
