import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import type { SampleResponse, ToolOut, ToolResult, ToolStats, ToolTemplate, WebhookTool } from '@/gen/api'
import { api, unwrap } from './client'

export type { SampleResponse, ToolOut, ToolResult, ToolStats, ToolTemplate, WebhookTool }

export const toolsQuery = queryOptions({
  queryKey: ['tools'],
  queryFn: () => unwrap(api.GET('/v1/tools')),
})

export const toolQuery = (id: string) =>
  queryOptions({
    queryKey: ['tools', id],
    queryFn: () => unwrap(api.GET('/v1/tools/{tool_id}', { params: { path: { tool_id: id } } })),
  })

/** A new, empty tool with a unique name. */
export function blankTool(taken: string[]): WebhookTool {
  let n = 1
  while (taken.includes(n === 1 ? 'new_tool' : `new_tool_${n}`)) n++
  return {
    kind: 'webhook',
    name: n === 1 ? 'new_tool' : `new_tool_${n}`,
    description: '',
    parameters: { type: 'object', properties: {}, required: [] },
    method: 'GET',
    url: 'https://',
    headers: {},
    body: null,
    timeout_ms: 8000,
    wait_message: null,
    failure_message: null,
    confirm: false,
    mock: null,
    create_only: false,
  }
}

function useInvalidate() {
  const qc = useQueryClient()
  return () => void qc.invalidateQueries({ queryKey: ['tools'] })
}

export function useCreateTool() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (definition: WebhookTool) => unwrap(api.POST('/v1/tools', { body: { definition } })),
    onSettled: done,
  })
}

export function useUpdateTool(id: string) {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (body: { definition?: WebhookTool; sample?: SampleResponse; clear_sample?: boolean }) =>
      unwrap(
        api.PATCH('/v1/tools/{tool_id}', {
          params: { path: { tool_id: id } },
          body: { clear_sample: false, ...body },
        }),
      ),
    onSettled: done,
  })
}

export function useDuplicateTool() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.POST('/v1/tools/{tool_id}/duplicate', { params: { path: { tool_id: id } } })),
    onSettled: done,
  })
}

export function useDeleteTool() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE('/v1/tools/{tool_id}', { params: { path: { tool_id: id } } })),
    onSettled: done,
  })
}

export function useTryTool(id: string) {
  return useMutation({
    mutationFn: (body: { arguments: Record<string, unknown>; variables?: Record<string, unknown> }) =>
      unwrap(
        api.POST('/v1/tools/{tool_id}/try', {
          params: { path: { tool_id: id } },
          body: { variables: {}, ...body },
        }),
      ),
  })
}

export const toolTemplatesQuery = queryOptions({
  queryKey: ['tools', 'templates'],
  queryFn: () => unwrap(api.GET('/v1/tools/templates')),
  staleTime: Infinity,
})

export const toolStatsQuery = queryOptions({
  queryKey: ['tools', 'stats'],
  queryFn: () => unwrap(api.GET('/v1/tools/stats', { params: { query: { days: 7 } } })),
})

export function useCreateFromTemplate() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (template: string) => unwrap(api.POST('/v1/tools/from-template', { body: { template } })),
    onSettled: done,
  })
}
