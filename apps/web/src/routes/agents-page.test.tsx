import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { ThemeProvider } from '@/components/layout/theme'
import { makeRouter } from '@/router'

const me = {
  id: '1',
  email: 'ana@example.com',
  display_name: 'Ana',
  role: 'owner',
  workspace_id: 'w',
  workspace_name: 'My workspace',
}

// What GET /v1/agents/templates answers: the API's one template registry (v1-launch T-2).
const templates = [
  { id: 'receptionist', name: 'Dental receptionist', text: 'Books visits.' },
  { id: 'vet_clinic', name: 'Vet clinic triage', text: 'Sorts after-hours calls.' },
  { id: 'blank', name: 'Blank', text: 'Start, one step, End.' },
].map(({ id, name, text }) => ({ id, name, description: text }))

function renderAgentsPage() {
  const created: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const path = new URL(req.url).pathname
      if (path.endsWith('/v1/agents/templates')) return Response.json(templates)
      if (path.endsWith('/v1/agents') && req.method === 'POST') {
        created.push(await req.json())
        return Response.json({ detail: 'stop here' }, { status: 503 })
      }
      if (path.endsWith('/v1/agents')) return Response.json([])
      return Response.json(me)
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(queryClient)
  router.update({ ...router.options, history: createMemoryHistory({ initialEntries: ['/agents'] }) })
  render(
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ThemeProvider>,
  )
  return created
}

describe('New agent dialog', () => {
  it('offers the templates the API lists, plus describing one', async () => {
    // v1-launch T-2 FR-1 AC-1
    renderAgentsPage()
    fireEvent.click((await screen.findAllByRole('button', { name: 'New agent' }))[0])
    expect(await screen.findByRole('radio', { name: /Vet clinic triage/ })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /Dental receptionist/ })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /Blank/ })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /Describe it/ })).toBeInTheDocument()
    expect(screen.getByText('Sorts after-hours calls.')).toBeInTheDocument()
  })

  it('creates the agent from the picked template', async () => {
    // v1-launch T-2 FR-1 AC-1
    const created = renderAgentsPage()
    fireEvent.click((await screen.findAllByRole('button', { name: 'New agent' }))[0])
    fireEvent.click(await screen.findByRole('radio', { name: /Vet clinic triage/ }))
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Riley' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create agent' }))
    await waitFor(() => expect(created).toEqual([{ name: 'Riley', template: 'vet_clinic', description: '' }]))
  })
})
