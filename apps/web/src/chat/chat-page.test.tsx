import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { ThemeProvider } from '@/components/layout/theme'
import { makeRouter } from '@/router'
import type { SessionEvent, TextSessionHandlers } from '@/api/text-session'

// The chat view's session: capture the handlers and what was sent, no socket.
const session = vi.hoisted(() => ({
  handlers: null as TextSessionHandlers | null,
  opts: null as unknown,
  sent: [] as string[],
}))
vi.mock('@/api/text-session', () => ({
  openTextSession: vi.fn(async (opts: unknown, handlers: TextSessionHandlers) => {
    session.opts = opts
    session.handlers = handlers
    return {
      sessionId: 's1',
      send: (t: string) => (t.trim() ? (session.sent.push(t.trim()), true) : false),
      end: () => {},
    }
  }),
}))

// Push-to-talk and Call: capture what the page wires up, no microphone or WebRTC.
const voice = vi.hoisted(() => ({
  ptt: null as null | { onText: (t: string) => void; onListening?: (on: boolean) => void },
  calls: [] as { opts: unknown; handlers: { onStatus?: (s: string) => void } }[],
  ended: 0,
}))
vi.mock('@/builder/use-push-to-talk', () => ({
  usePushToTalk: (o: { onText: (t: string) => void; onListening?: (on: boolean) => void }) => {
    voice.ptt = o
    return { state: 'idle', start: vi.fn(async () => {}), stop: vi.fn() }
  },
}))
vi.mock('@/api/voice', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/voice')>()),
  createVoiceCall: (opts: unknown, handlers: { onStatus?: (s: string) => void }) => {
    voice.calls.push({ opts, handlers })
    return {
      sessionId: 'v1',
      localStream: null,
      start: async () => handlers.onStatus?.('live'),
      end: () => {
        voice.ended++
        handlers.onStatus?.('ended')
      },
      setMuted: () => {},
    }
  },
}))

const me = {
  id: '1',
  email: 'ana@example.com',
  display_name: 'Ana',
  role: 'owner',
  workspace_id: 'w',
  workspace_name: 'W',
}
const agent = (live: number | null) => ({
  id: 'a1',
  name: 'Riverside Vets',
  live_version: live,
  node_count: 3,
  draft_revision: 4,
  updated_at: '2026-12-20T00:00:00Z',
  created_at: '2026-12-20T00:00:00Z',
})
const version = {
  number: 3,
  message: 'v3',
  created_at: '2026-12-20T00:00:00Z',
  spec: {
    settings: { language: 'en' },
    graph: { nodes: [{ id: 'greet', type: 'agent_step', data: { label: 'Greeting' } }], edges: [] },
  },
}

function renderAt(path: string, live: number | null) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (req: Request) => {
      const p = new URL(req.url).pathname
      if (p.endsWith('/v1/agents/a1/versions/3')) return Response.json(version)
      if (p.endsWith('/v1/agents/a1')) return Response.json(agent(live))
      if (p.endsWith('/v1/agents'))
        return Response.json([agent(live), { ...agent(null), id: 'a2', name: 'Draft only' }])
      if (p.endsWith('/v1/tts')) return new Response('no tts', { status: 503 })
      return Response.json(me)
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const router = makeRouter(queryClient)
  router.update({ ...router.options, history: createMemoryHistory({ initialEntries: [path] }) })
  render(
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ThemeProvider>,
  )
}

const emit = (event: SessionEvent) => act(() => session.handlers?.onEvent(event))

afterEach(() => {
  session.handlers = null
  session.sent = []
  vi.unstubAllGlobals()
})

describe('chat view', () => {
  it('explains and links back when the agent has no live version (live-chat AC-2)', async () => {
    renderAt('/agents/a1/chat', null)
    expect(await screen.findByText(/isn’t published yet/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back to the builder' })).toHaveAttribute('href', '/agents/a1')
  })

  it('talks to the live version: a typed turn is sent and both lines show (live-chat AC-3)', async () => {
    renderAt('/agents/a1/chat', 3)
    expect(await screen.findByText('live v3')).toBeInTheDocument()
    await vi.waitFor(() => expect(session.handlers).not.toBeNull())
    expect(session.opts).toEqual({ agentId: 'a1', target: 'live' })
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled() // not connected yet
    act(() => session.handlers?.onOpen?.())

    fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), { target: { value: 'Hi there' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(session.sent).toEqual(['Hi there'])
    expect(screen.getByRole('img', { name: 'Thinking' })).toBeInTheDocument()

    emit({ type: 'node_enter', node_id: 'greet' })
    emit({ type: 'user_message', text: 'Hi there' })
    emit({ type: 'assistant_message', text: 'Hello! How can I help?', node_id: 'greet' })
    const lines = screen.getByRole('list', { name: 'Conversation' })
    expect(lines).toHaveTextContent('Hi there')
    expect(lines).toHaveTextContent('Hello! How can I help?')
    expect(screen.getByText(/Greeting/)).toBeInTheDocument() // the current step under the orb (FR-10)
  })

  it('mutes replies with the switch (live-chat AC-4)', async () => {
    renderAt('/agents/a1/chat', 3)
    fireEvent.click(await screen.findByRole('button', { name: /Replies spoken/ }))
    expect(screen.getByRole('button', { name: /Replies muted/ })).toHaveAttribute('aria-pressed', 'false')
  })

  it('offers Open chat only for agents with a live version (live-chat AC-2)', async () => {
    renderAt('/agents', 3)
    const links = await screen.findAllByRole('button', { name: 'Open chat' })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', '/agents/a1/chat')
  })

  it('shows what the agent collects and sends a clicked choice (live-chat AC-8, AC-10)', async () => {
    renderAt('/agents/a1/chat', 3)
    await vi.waitFor(() => expect(session.handlers).not.toBeNull())
    act(() => session.handlers?.onOpen?.())
    emit({ type: 'variable_set', name: 'pet_name', value: 'Rex' })
    expect(screen.getByRole('region', { name: 'What I know so far' })).toHaveTextContent('Rex')
    emit({
      type: 'card',
      card: { kind: 'choices', title: 'Pick a time', options: ['Monday 9am', 'Tuesday 2pm'] },
    })
    expect(screen.getByRole('region', { name: 'Pick a time' })).toHaveAttribute('aria-current', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Tuesday 2pm' }))
    expect(session.sent).toEqual(['Tuesday 2pm'])
  })

  it('sends a push-to-talk turn through the same session as typed ones (live-chat AC-3)', async () => {
    renderAt('/agents/a1/chat', 3)
    await vi.waitFor(() => expect(session.handlers).not.toBeNull())
    act(() => session.handlers?.onOpen?.())
    fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), { target: { value: 'Typed first' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    act(() => voice.ptt?.onListening?.(true))
    expect(screen.getByRole('img', { name: 'Listening' })).toBeInTheDocument()
    act(() => voice.ptt?.onText('Spoken second'))
    expect(session.sent).toEqual(['Typed first', 'Spoken second'])
    expect(screen.getByRole('button', { name: 'Talk' })).toBeEnabled()
  })

  it('calls the live version and keeps the message box off until End call (live-chat AC-5)', async () => {
    renderAt('/agents/a1/chat', 3)
    await vi.waitFor(() => expect(session.handlers).not.toBeNull())
    act(() => session.handlers?.onOpen?.())
    fireEvent.click(screen.getByRole('button', { name: 'Call' }))
    const box = screen.getByRole('textbox', { name: 'Message' })
    await vi.waitFor(() => expect(box).toBeDisabled())
    expect(voice.calls.at(-1)?.opts).toEqual({ agentId: 'a1', target: 'live' })
    expect(box).toHaveAttribute('placeholder', 'On a call. End call to type again.')
    fireEvent.click(screen.getByRole('button', { name: 'End call' }))
    expect(voice.ended).toBe(1)
    expect(screen.getAllByText('Call started')).toHaveLength(1)
    expect(screen.getAllByText('Call ended')).toHaveLength(1)
    expect(box).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Call' })).toBeInTheDocument()
  })
})
