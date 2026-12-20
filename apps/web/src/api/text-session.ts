import { startSession } from '@/api/sessions'
import type { SessionTarget } from '@/api/sessions'

/** One message off the session stream: its type plus whatever the engine attached. */
export type SessionEvent = Record<string, unknown> & { type: string }

export type TextSessionHandlers = {
  onOpen?: () => void
  onEvent: (e: SessionEvent) => void
  /** code >= 4000 means the server refused; reason is its message. */
  onClose?: (code: number, reason: string) => void
}

export type TextSession = {
  sessionId: string
  /** Sends a user turn. Returns false (and sends nothing) if the text is blank after trim or the socket is not open. */
  send: (text: string) => boolean
  /** Sends {"type":"end"} if open, then closes the socket. Safe to call twice. */
  end: () => void
}

/** Seam for tests: the socket factory and the session-starting call (live-chat T-1). */
export type TextSessionDeps = {
  startSession: typeof import('@/api/sessions').startSession
  openSocket: (url: string) => WebSocket
}

/**
 * The text console's session client: starts a session, opens its stream socket and hands back
 * the two actions the console needs — talk and hang up. Errors from `startSession` propagate so
 * the caller can show them (a 422 arrives as NotRunnableError with its issues).
 */
export async function openTextSession(
  opts: { agentId: string; target: SessionTarget; endUserId?: string | null },
  handlers: TextSessionHandlers,
  deps: Partial<TextSessionDeps> = {},
): Promise<TextSession> {
  const start = deps.startSession ?? startSession
  const open = deps.openSocket ?? ((url: string) => new WebSocket(url))
  const { session_id, stream_url } = await start({
    agent_id: opts.agentId,
    target: opts.target,
    end_user_id: opts.endUserId?.trim() || null,
  })
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const socket = open(`${proto}://${location.host}${stream_url}`)
  socket.onopen = () => handlers.onOpen?.()
  socket.onmessage = (m) => handlers.onEvent(JSON.parse(m.data as string) as SessionEvent)
  socket.onclose = (ev) => handlers.onClose?.(ev.code, ev.reason)

  let ended = false
  return {
    sessionId: session_id,
    send(text: string) {
      const trimmed = text.trim()
      if (!trimmed || socket.readyState !== WebSocket.OPEN) return false
      socket.send(JSON.stringify({ type: 'user_message', text: trimmed }))
      return true
    },
    end() {
      if (ended) return
      ended = true
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'end' }))
      socket.close()
    },
  }
}
