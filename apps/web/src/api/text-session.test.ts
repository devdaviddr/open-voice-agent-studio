import { describe, expect, it, vi } from 'vitest'
import { openTextSession, type SessionEvent } from './text-session'

const STREAM = '/rt/v1/sessions/s1/stream?token=t'

/** The socket half of the seam: records what the client sent, and lets the test drive the handlers. */
class FakeSocket {
  readyState: number
  sent: string[] = []
  close = vi.fn()
  onopen: (() => void) | null = null
  onmessage: ((m: { data: string }) => void) | null = null
  onclose: ((ev: { code: number; reason: string }) => void) | null = null

  constructor(readyState: number = WebSocket.OPEN) {
    this.readyState = readyState
  }
  send(data: string): void {
    this.sent.push(data)
  }
  open(): void {
    this.readyState = WebSocket.OPEN
    this.onopen?.()
  }
  emit(event: SessionEvent): void {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
  closeWith(code: number, reason: string): void {
    this.readyState = WebSocket.CLOSED
    this.onclose?.({ code, reason })
  }
}

async function openSession(socket: FakeSocket, endUserId: string | null | undefined = '  caller-1  ') {
  const startSession = vi.fn(async () => ({ session_id: 's1', stream_url: STREAM }))
  const urls: string[] = []
  const events: SessionEvent[] = []
  const closes: Array<[number, string]> = []
  const opened: number[] = []
  const session = await openTextSession(
    { agentId: 'agent-1', target: 'draft', endUserId },
    {
      onOpen: () => opened.push(1),
      onEvent: (e) => events.push(e),
      onClose: (code, reason) => closes.push([code, reason]),
    },
    {
      startSession,
      openSocket: (url) => {
        urls.push(url)
        return socket as unknown as WebSocket
      },
    },
  )
  return { session, startSession, urls, events, closes, opened }
}

describe('openTextSession', () => {
  it('starts the session and opens the stream socket for it', async () => {
    const { session, startSession, urls } = await openSession(new FakeSocket(WebSocket.CONNECTING))
    expect(startSession).toHaveBeenCalledWith({
      agent_id: 'agent-1',
      target: 'draft',
      end_user_id: 'caller-1',
    })
    expect(urls).toEqual([`ws://${location.host}${STREAM}`])
    expect(session.sessionId).toBe('s1')
  })

  it('sends an empty end user as null', async () => {
    const { startSession } = await openSession(new FakeSocket(), '')
    expect(startSession).toHaveBeenCalledWith({ agent_id: 'agent-1', target: 'draft', end_user_id: null })
  })

  it('fires onOpen on open and parses streamed events into onEvent', async () => {
    const socket = new FakeSocket(WebSocket.CONNECTING)
    const { opened, events } = await openSession(socket)
    expect(opened).toHaveLength(0)
    socket.open()
    expect(opened).toHaveLength(1)
    socket.emit({ type: 'assistant_message', text: 'Hi there.', seq: 2 })
    expect(events).toEqual([{ type: 'assistant_message', text: 'Hi there.', seq: 2 }])
  })

  it('sends a trimmed turn only while the socket is open', async () => {
    const socket = new FakeSocket(WebSocket.CONNECTING)
    const { session } = await openSession(socket)
    expect(session.send('hello')).toBe(false)
    expect(socket.sent).toEqual([])
    socket.readyState = WebSocket.OPEN
    expect(session.send('  hi ')).toBe(true)
    expect(session.send('   ')).toBe(false)
    expect(socket.sent).toEqual(['{"type":"user_message","text":"hi"}'])
  })

  it('end() hangs up once: sends end, closes, and a second call does nothing', async () => {
    const socket = new FakeSocket(WebSocket.OPEN)
    const { session } = await openSession(socket)
    session.end()
    expect(socket.sent).toEqual(['{"type":"end"}'])
    expect(socket.close).toHaveBeenCalledTimes(1)
    session.end()
    expect(socket.sent).toEqual(['{"type":"end"}'])
    expect(socket.close).toHaveBeenCalledTimes(1)
  })

  it('reports the close code and reason', async () => {
    const socket = new FakeSocket(WebSocket.OPEN)
    const { closes } = await openSession(socket)
    socket.closeWith(4003, 'Agent is not runnable')
    expect(closes).toEqual([[4003, 'Agent is not runnable']])
  })
})
