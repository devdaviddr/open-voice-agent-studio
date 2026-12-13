import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { SetupCheckCard } from './setup-check'

const stage = (id: string, label: string, status: string, ms: number | null, detail: string | null) => ({
  id,
  label,
  status,
  ms,
  detail,
})

function renderCard(body: unknown, isOwner = true) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json(body)),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <SetupCheckCard isOwner={isOwner} />
    </QueryClientProvider>,
  )
}

describe('SetupCheckCard', () => {
  it('lists every stage with its latency when the stack works', async () => {
    // reference-stack AC-1
    renderCard({
      ok: true,
      total_ms: 2400,
      model: 'qwen-q2',
      models: ['qwen-q2'],
      stages: [
        stage('llm', 'LLM endpoint, key and model', 'ok', 120, 'serves qwen-q2'),
        stage('speak', 'Kokoro says a canned line', 'ok', 300, '40 KB of audio'),
      ],
    })
    fireEvent.click(screen.getByRole('button', { name: 'Run setup check' }))
    expect(await screen.findByText('All stages ok in 2.4 s. Model: qwen-q2.')).toBeTruthy()
    expect(screen.getByText('120 ms')).toBeTruthy()
    expect(screen.getByText('serves qwen-q2')).toBeTruthy()
  })

  it('names a refused key and shows the skipped stage', async () => {
    // reference-stack AC-2
    renderCard({
      ok: false,
      total_ms: 900,
      model: null,
      models: [],
      stages: [
        stage('llm', 'LLM endpoint, key and model', 'failed', 80, 'authentication refused'),
        stage('reply', 'The LLM answers', 'skipped', null, 'skipped'),
      ],
    })
    fireEvent.click(screen.getByRole('button', { name: 'Run setup check' }))
    expect(await screen.findByText('authentication refused')).toBeTruthy()
    expect(screen.getByText('Some stages need attention.')).toBeTruthy()
    expect(screen.getAllByText('skipped').length).toBeGreaterThan(0)
  })

  it('is disabled for members', () => {
    renderCard({}, false)
    expect((screen.getByRole('button', { name: 'Run setup check' }) as HTMLButtonElement).disabled).toBe(true)
  })
})
