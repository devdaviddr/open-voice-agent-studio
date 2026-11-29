import { queryOptions } from '@tanstack/react-query'
import type { AgentSpec } from '@/gen/agent-spec'
import type { AssistantMessage, ProposalOut, ThreadOut } from '@/gen/api'
import { ApiError, api, unwrap } from './client'

export type { AssistantMessage, ProposalOut, ThreadOut }

export const threadQuery = (agentId: string) =>
  queryOptions({
    queryKey: ['assistant', agentId],
    queryFn: () =>
      unwrap(api.GET('/v1/agents/{agent_id}/assistant', { params: { path: { agent_id: agentId } } })),
  })

export async function openAssistantStream(agentId: string): Promise<WebSocket> {
  const { stream_url } = await unwrap(
    api.POST('/v1/agents/{agent_id}/assistant/session', { params: { path: { agent_id: agentId } } }),
  )
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return new WebSocket(`${proto}://${location.host}${stream_url}`)
}

/** The draft moved since the proposal was made (spec/builder-assistant FR-6). */
export class StaleProposalError extends ApiError {}

/** Accepting returns the spec to apply; drafted tools now exist with real ids. */
export async function acceptProposal(agentId: string, proposalId: string): Promise<AgentSpec> {
  const { data, error, response } = await api.POST(
    '/v1/agents/{agent_id}/assistant/proposals/{proposal_id}/accept',
    {
      params: { path: { agent_id: agentId, proposal_id: proposalId } },
    },
  )
  if (response.status === 409) {
    const detail = (error as { detail?: string } | undefined)?.detail
    throw new StaleProposalError(409, detail ?? 'The draft changed since this was proposed.')
  }
  if (!response.ok || !data) throw new ApiError(response.status, `Could not apply (${response.status})`)
  return data.spec
}

export const rejectProposal = (agentId: string, proposalId: string) =>
  unwrap(
    api.POST('/v1/agents/{agent_id}/assistant/proposals/{proposal_id}/reject', {
      params: { path: { agent_id: agentId, proposal_id: proposalId } },
    }),
  )

export const clearThread = (agentId: string) =>
  unwrap(api.DELETE('/v1/agents/{agent_id}/assistant', { params: { path: { agent_id: agentId } } }))

/**
 * A description typed in "New agent → Describe it", waiting for the builder to open the assistant
 * and send it (in memory only; a reload simply opens the builder as usual).
 */
export const assistantIntent = (() => {
  let pending: { agentId: string; text: string } | null = null
  return {
    set: (agentId: string, text: string) => {
      pending = { agentId, text }
    },
    peek: (agentId: string) => (pending?.agentId === agentId ? pending.text : null),
    take: (agentId: string) => {
      const text = pending?.agentId === agentId ? pending.text : null
      if (text !== null) pending = null
      return text
    },
  }
})()
