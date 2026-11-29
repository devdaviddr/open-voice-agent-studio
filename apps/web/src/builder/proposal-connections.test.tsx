import { describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRootRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import { ProposalConnections } from './proposal-connections'

const connections = (connected: string[]) => ({
  redirect_uri: 'http://localhost:5173/api/v1/connections/callback',
  providers: [
    { id: 'google', title: 'Google', kind: 'oauth', scopes: [], docs_url: 'https://example.com' },
    { id: 'notion', title: 'Notion', kind: 'oauth', scopes: [], docs_url: 'https://example.com' },
    { id: 'obsidian', title: 'Obsidian', kind: 'key', scopes: [], docs_url: 'https://example.com' },
  ],
  apps: [],
  connections: connected.map((provider) => ({
    provider,
    account: 'ana@clinic.example',
    scopes: [],
    status: 'connected',
    connected_at: '2026-11-29T00:00:00Z',
    last_used_at: null,
  })),
})

function renderWith(
  role: 'owner' | 'member',
  connected: string[],
  needs: ('google' | 'notion' | 'obsidian')[],
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const path = new URL(req.url).pathname
      if (path.endsWith('/v1/connections')) return Response.json(connections(connected))
      return Response.json({ id: '1', email: 'a@b.c', role, workspace_id: 'w', workspace_name: 'W' })
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const rootRoute = createRootRoute({ component: () => <ProposalConnections needs={needs} /> })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

// integrations AC-9 (FR-9): a proposal using an unconnected provider says so and offers Connect.
describe('ProposalConnections', () => {
  it('offers the owner Connect for an unconnected provider', async () => {
    renderWith('owner', ['google'], ['notion'])
    expect(await screen.findByRole('button', { name: 'Connect Notion' })).toBeInTheDocument()
    expect(screen.getByText(/Notion is not connected yet/)).toBeInTheDocument()
  })

  // integrations AC-13 (FR-13): the same for Obsidian.
  it('offers the owner Connect for Obsidian', async () => {
    renderWith('owner', [], ['obsidian'])
    expect(await screen.findByRole('button', { name: 'Connect Obsidian' })).toBeInTheDocument()
    expect(screen.getByText(/Obsidian is not connected yet/)).toBeInTheDocument()
  })

  it('tells a member to ask the owner instead of offering Connect', async () => {
    renderWith('member', [], ['notion'])
    expect(await screen.findByText(/Ask the workspace owner/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Connect/ })).not.toBeInTheDocument()
  })

  it('drops a provider once it is connected', async () => {
    renderWith('owner', ['notion'], ['notion'])
    // Connections load, then nothing is left to connect.
    await vi.waitFor(() => expect(screen.queryByText(/not connected yet/)).not.toBeInTheDocument())
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByRole('button', { name: 'Connect Notion' })).not.toBeInTheDocument()
  })
})
