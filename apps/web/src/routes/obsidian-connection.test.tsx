import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ConnectionOut, ProviderOut } from '@/api/connections'
import { ObsidianSection } from './obsidian-connection'

const PROVIDER: ProviderOut = {
  id: 'obsidian',
  title: 'Obsidian',
  kind: 'key',
  scopes: [],
  docs_url: 'https://github.com/coddingtonbear/obsidian-local-rest-api',
}
const CONNECTION: ConnectionOut = {
  provider: 'obsidian',
  account: 'https://obsidian-api.example.lan',
  scopes: [],
  status: 'connected',
  connected_at: '2026-11-29T00:00:00Z',
  last_used_at: null,
}

type Sent = { method: string; path: string; body: unknown }

function renderSection(connection?: ConnectionOut, isOwner = true) {
  const sent: Sent[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const path = new URL(req.url).pathname
      const text = await req.text()
      sent.push({ method: req.method, path, body: text ? JSON.parse(text) : null })
      if (path.endsWith('/obsidian/test'))
        return Response.json({ ok: true, authenticated: true, message: 'Connected (vault reachable).' })
      if (path.endsWith('/v1/connections/obsidian') && req.method === 'PUT')
        return Response.json({
          provider: 'obsidian',
          base_url: 'https://obsidian-api.example.lan',
          api_key: { set: true },
          status: 'connected',
          connected_at: '2026-11-29T00:00:00Z',
          last_used_at: null,
        })
      return Response.json({ redirect_uri: '', providers: [PROVIDER], apps: [], connections: [] })
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <ObsidianSection provider={PROVIDER} connection={connection} isOwner={isOwner} />
    </QueryClientProvider>,
  )
  return sent
}

afterEach(() => vi.unstubAllGlobals())

// integrations AC-13 (FR-10, FR-13): the owner saves the address and key, then tests them.
describe('ObsidianSection', () => {
  it('saves the address and key, and never shows a saved key', async () => {
    const sent = renderSection()
    expect(screen.getByText('not connected')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Save Obsidian' })
    expect(save).toBeDisabled() // a first save needs the key
    fireEvent.change(screen.getByLabelText('Obsidian address'), {
      target: { value: 'https://obsidian-api.example.lan/' },
    })
    fireEvent.change(screen.getByLabelText('Obsidian API key'), { target: { value: 'k-123' } })
    fireEvent.click(save)
    await vi.waitFor(() =>
      expect(sent.find((r) => r.method === 'PUT')?.body).toEqual({
        base_url: 'https://obsidian-api.example.lan/',
        api_key: 'k-123',
      }),
    )
    await vi.waitFor(() => expect(screen.getByLabelText('Obsidian API key')).toHaveValue(''))
  })

  it('tests a saved connection and shows the result', async () => {
    const sent = renderSection(CONNECTION)
    expect(screen.getByText('connected')).toBeInTheDocument()
    expect(screen.getByLabelText('Obsidian address')).toHaveValue(CONNECTION.account)
    expect(screen.getByLabelText('Obsidian API key')).toHaveAttribute(
      'placeholder',
      'Saved. Type to replace it.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Test Obsidian' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Connected (vault reachable).')
    expect(sent.some((r) => r.method === 'POST' && r.path.endsWith('/v1/connections/obsidian/test'))).toBe(
      true,
    )
    expect(screen.getByRole('button', { name: 'Disconnect Obsidian' })).toBeInTheDocument()
  })

  it('shows members the status without the form', () => {
    renderSection(CONNECTION, false)
    expect(screen.queryByLabelText('Obsidian API key')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Test Obsidian' })).not.toBeInTheDocument()
  })
})
