import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { type Scenario } from '@/api/evals'
import { RunResults, ScenarioForm } from './scenarios'

const scenario: Scenario = {
  id: 'sc-1',
  agent_id: 'agent-1',
  name: 'Refund caller',
  mode: 'text',
  caller: { kind: 'scripted', turns: ['I booked the wrong date'] },
  checks: [
    { kind: 'exact', on: 'outcome', equals: 'booked' },
    { kind: 'judged', text: 'The agent apologised' },
  ],
  audio_presets: [],
  created_at: '2026-11-29T00:00:00Z',
}

type ScenarioBody = {
  name: string
  caller: { kind: string; goal: string; description: string; max_turns: number }
  checks: { kind: string; text?: string }[]
}

/** Renders the form with a fetch stub that records every POST to /scenarios. */
function renderForm(posts: { path: string; body: ScenarioBody }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const path = new URL(req.url).pathname
      if (path.endsWith('/scenarios')) {
        posts.push({ path, body: (await req.json()) as ScenarioBody })
        return Response.json(scenario)
      }
      return Response.json([])
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <ScenarioForm agentId="agent-1" />
    </QueryClientProvider>,
  )
}

describe('ScenarioForm', () => {
  // evals FR-2: the caller selector defaults to scripted lines and hides nothing else.
  it('starts with the scripted caller', () => {
    renderForm([])
    expect((document.getElementById('scenario-caller') as HTMLSelectElement).value).toBe('scripted')
    expect(screen.getByLabelText('What the caller says, one line per turn')).toBeInTheDocument()
  })

  // evals FR-2: a persona scenario carries its goal, description, max turns and judged criteria.
  it('saves a persona scenario with a goal and judged criteria', async () => {
    const posts: { path: string; body: ScenarioBody }[] = []
    renderForm(posts)
    fireEvent.change(screen.getByLabelText('Caller'), { target: { value: 'persona' } })
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Apology check' } })
    fireEvent.change(screen.getByLabelText('Goal'), { target: { value: 'Get a refund' } })
    fireEvent.change(screen.getByLabelText('Judged criteria (optional, one per line)'), {
      target: { value: 'The agent apologised' },
    })
    expect(screen.queryByLabelText('What the caller says, one line per turn')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add scenario' }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0].path.endsWith('/scenarios')).toBe(true)
    expect(posts[0].body.name).toBe('Apology check')
    expect(posts[0].body.caller).toEqual({
      kind: 'persona',
      goal: 'Get a refund',
      description: '',
      max_turns: 8,
    })
    expect(posts[0].body.checks).toContainEqual({ kind: 'judged', text: 'The agent apologised' })
  })

  // evals FR-2: a persona with no goal has nothing to play, so Add stays disabled.
  it('disables Add for a persona with no goal', async () => {
    const posts: { path: string; body: ScenarioBody }[] = []
    renderForm(posts)
    fireEvent.change(screen.getByLabelText('Caller'), { target: { value: 'persona' } })
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Apology check' } })
    const add = screen.getByRole('button', { name: 'Add scenario' })
    expect(add).toBeDisabled()
    fireEvent.click(add)
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(posts).toHaveLength(0)
  })
})

const runDetail = {
  id: 'run-1',
  agent_id: 'agent-1',
  status: 'done',
  repeats: 1,
  results: [
    {
      id: 'res-1',
      scenario_id: 'sc-1',
      repeat: 1,
      status: 'passed',
      error: null,
      session_id: null,
      checks: [{ check_index: 1, passed: false, reasoning: 'It never apologised.', judged: true }],
    },
  ],
  summary: [],
  scenario_ids: ['sc-1'],
  started_at: '2026-11-29T00:00:00Z',
  started_by: 'user-1',
  created_at: '2026-11-29T00:00:00Z',
  finished_at: '2026-11-29T00:01:00Z',
  draft_revision: null,
  version_number: null,
}

/** Renders RunResults against a stubbed run detail whose results come from `results`. */
function renderRun(results: unknown[]) {
  const fetchStub = vi.fn(async (req: Request) => {
    if (new URL(req.url).pathname.endsWith('/eval-runs/run-1')) {
      return Response.json({ ...runDetail, results })
    }
    return Response.json([])
  })
  vi.stubGlobal('fetch', fetchStub)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <RunResults agentId="agent-1" runId="run-1" scenarios={[scenario]} />
    </QueryClientProvider>,
  )
  return fetchStub
}

// evals FR-5: the judge explains each verdict of the newest finished run.
describe('RunResults', () => {
  it('shows a Not met verdict with the judge reasoning', async () => {
    renderRun(runDetail.results)
    expect(await screen.findByText('Judged checks in the latest run')).toBeInTheDocument()
    expect(screen.getByText(/Refund caller · repeat 1/)).toBeInTheDocument()
    expect(screen.getByText('The agent apologised')).toBeInTheDocument()
    expect(screen.getByText('Not met')).toBeInTheDocument()
    expect(screen.getByText('It never apologised.')).toBeInTheDocument()
  })

  // evals FR-5: repeats with no judged checks render nothing at all.
  it('renders nothing when no repeat has judged checks', async () => {
    const fetchStub = renderRun([
      {
        id: 'res-1',
        scenario_id: 'sc-1',
        repeat: 1,
        status: 'passed',
        error: null,
        session_id: null,
        checks: [{ check_index: 0, passed: true, reasoning: null, judged: false }],
      },
    ])
    await waitFor(() => expect(fetchStub.mock.calls.length).toBeGreaterThan(0))
    expect(screen.queryByText('Judged checks in the latest run')).not.toBeInTheDocument()
  })
})
