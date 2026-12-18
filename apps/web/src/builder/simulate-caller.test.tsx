import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { Scenario } from '@/api/evals'
import { simulatedTurnLimit } from '@/api/simulated-caller'
import { SimulateCallerPicker, type SimulateCallerChoice } from './simulate-caller'

const base = { agent_id: 'agent-1', checks: [], audio_presets: [], created_at: '2026-12-17T00:00:00Z' }
const scenarios: Scenario[] = [
  {
    ...base,
    id: 'p-1',
    name: 'Worried owner',
    mode: 'text',
    caller: { kind: 'persona', goal: 'Get help', description: '', max_turns: 8 },
  },
  {
    ...base,
    id: 's-1',
    name: 'Chocolate emergency',
    mode: 'voice',
    audio_presets: ['phone_band'],
    caller: { kind: 'scripted', turns: ['My dog ate chocolate.', 'About ten minutes ago.'] },
  },
  {
    ...base,
    id: 's-2',
    name: 'Saturday hours',
    mode: 'text',
    caller: { kind: 'scripted', turns: ['When do you open on Saturday?'] },
    caller_voice_id: 'bm_george',
  },
]

function renderPicker(opts: { scenarios?: Scenario[]; agentVoice?: string } = {}) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string) => {
      const path = typeof input === 'string' ? input : new URL(input.url).pathname
      if (path.endsWith('/scenarios')) return Response.json(opts.scenarios ?? scenarios)
      if (path.endsWith('/v1/voices'))
        return Response.json({
          default: 'af_heart',
          voices: ['af_heart', 'af_bella', 'am_adam', 'bm_george'],
        })
      return Response.json({ detail: 'no route' }, { status: 404 })
    }),
  )
  const started: SimulateCallerChoice[] = []
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <SimulateCallerPicker
        agentId="agent-1"
        agentVoice={opts.agentVoice ?? 'af_heart'}
        onStart={(c) => started.push(c)}
      />
    </QueryClientProvider>,
  )
  return started
}

describe('SimulateCallerPicker (v1-launch T-6)', () => {
  it('offers scripted and persona scenarios alike (FR-9; T-7 FR-11)', async () => {
    renderPicker()
    const select = await screen.findByLabelText('Scenario')
    await screen.findByRole('option', { name: 'Chocolate emergency' })
    const options = Array.from((select as HTMLSelectElement).options).map((o) => o.text)
    expect(options).toEqual(['Worried owner (persona)', 'Chocolate emergency', 'Saturday hours'])
  })

  it('starts a persona scenario with its turn limit (v1-launch T-7; FR-11, FR-12)', async () => {
    const started = renderPicker()
    await screen.findByRole('option', { name: 'Worried owner (persona)' })
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 'p-1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Simulate a caller' }))
    expect(started).toEqual([
      {
        scenarioName: 'Worried owner',
        caller: { kind: 'persona', scenarioId: 'p-1', maxTurns: 8, goal: 'Get help' },
        voice: 'af_bella',
      },
    ])
  })

  it('starts the chosen scenario in a voice other than the agent’s (FR-9, FR-10, AC-6)', async () => {
    const started = renderPicker()
    await screen.findByRole('option', { name: 'Chocolate emergency' })
    expect((screen.getByLabelText('Caller voice') as HTMLSelectElement).value).toBe('af_bella')
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 's-1' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Simulate a caller' }))
    expect(started).toEqual([
      {
        scenarioName: 'Chocolate emergency',
        caller: { kind: 'scripted', turns: ['My dog ate chocolate.', 'About ten minutes ago.'] },
        voice: 'af_bella',
      },
    ])
  })

  it('lets the builder change the caller voice, but never to the agent’s (FR-10)', async () => {
    const started = renderPicker()
    await screen.findByRole('option', { name: 'Chocolate emergency' })
    const voice = screen.getByLabelText('Caller voice') as HTMLSelectElement
    expect(Array.from(voice.options).map((o) => o.value)).not.toContain('af_heart')
    fireEvent.change(voice, { target: { value: 'am_adam' } })
    fireEvent.click(screen.getByRole('button', { name: 'Simulate a caller' }))
    expect(started.at(-1)?.voice).toBe('am_adam')
  })

  it('uses the scenario’s own caller voice when it has one (FR-10)', async () => {
    const started = renderPicker()
    await screen.findByRole('option', { name: 'Saturday hours' })
    fireEvent.change(screen.getByLabelText('Scenario'), { target: { value: 's-2' } })
    expect((screen.getByLabelText('Caller voice') as HTMLSelectElement).value).toBe('bm_george')
    fireEvent.click(screen.getByRole('button', { name: 'Simulate a caller' }))
    expect(started.at(-1)).toMatchObject({ scenarioName: 'Saturday hours', voice: 'bm_george' })
  })

  it('explains what is missing when the agent has no scenario (FR-9)', async () => {
    renderPicker({ scenarios: [] })
    expect(await screen.findByText(/Add a scenario with scripted turns or a persona/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Simulate a caller' })).not.toBeInTheDocument()
  })
})

describe('simulatedTurnLimit (0.9.0 review)', () => {
  it("uses the scenario's own length or limit, not a fixed cap", () => {
    const turns = Array.from({ length: 15 }, (_, i) => `Line ${i + 1}`)
    expect(simulatedTurnLimit({ kind: 'scripted', turns })).toBe(15)
    expect(simulatedTurnLimit({ kind: 'persona', maxTurns: 30 })).toBe(30)
  })
})
