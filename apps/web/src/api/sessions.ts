import { queryOptions } from '@tanstack/react-query'
import type { Issue } from '@/gen/api'
import { ApiError, api, unwrap } from './client'

export type SessionTarget = 'draft' | 'live' | number

export class NotRunnableError extends ApiError {
  readonly issues: Issue[]
  constructor(message: string, issues: Issue[]) {
    super(422, message)
    this.issues = issues
  }
}

export async function startSession(body: {
  agent_id: string
  target: SessionTarget
  mode?: 'text' | 'voice'
  end_user_id?: string | null
  variables?: Record<string, unknown>
}) {
  const { data, error, response } = await api.POST('/v1/sessions', {
    body: { variables: {}, mode: 'text', ...body },
  })
  if (response.status === 422 && error && 'issues' in error) {
    const e = error as { detail: string; issues: Issue[] }
    throw new NotRunnableError(e.detail, e.issues)
  }
  if (!response.ok || !data) {
    const detail = (error as { detail?: string } | undefined)?.detail
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : `Could not start (${response.status})`,
    )
  }
  return data
}

/** One ICE server as `RTCPeerConnection` takes it (voice FR-11). */
export type IceServer = { urls: string[]; username: string; credential: string }

/**
 * The call's ICE/TURN servers. Empty when the install runs no TURN relay. A failure is not fatal:
 * the call then tries host ICE only, as it did before the relay existed.
 */
export async function voiceIceServers(sessionId: string): Promise<IceServer[]> {
  try {
    const { data } = await api.GET('/v1/sessions/{session_id}/voice/ice-servers', {
      params: { path: { session_id: sessionId } },
    })
    return data?.ice_servers ?? []
  } catch {
    return []
  }
}

export const sessionsQuery = (agentId?: string) =>
  queryOptions({
    queryKey: ['sessions', agentId ?? 'all'],
    queryFn: () =>
      unwrap(api.GET('/v1/sessions', { params: { query: agentId ? { agent_id: agentId } : {} } })),
  })

export const sessionQuery = (id: string) =>
  queryOptions({
    queryKey: ['sessions', 'detail', id],
    queryFn: () => unwrap(api.GET('/v1/sessions/{session_id}', { params: { path: { session_id: id } } })),
  })

// Demo stage T-6 (FR-16): a live call's session is polled every 2 s by the console and every
// 500 ms while the demo stage is open. Both observe one query key, so the shorter interval wins.
export const CONSOLE_POLL_MS = 2000
export const STAGE_POLL_MS = 500
export const livePollInterval = (stageOpen: boolean) => (stageOpen ? STAGE_POLL_MS : CONSOLE_POLL_MS)

// T-6: the sessions API latency view — per-turn breakdown + p50 (FR-9).
export const sessionLatencyQuery = (id: string) =>
  queryOptions({
    queryKey: ['sessions', 'latency', id],
    queryFn: () =>
      unwrap(api.GET('/v1/sessions/{session_id}/latency', { params: { path: { session_id: id } } })),
  })
