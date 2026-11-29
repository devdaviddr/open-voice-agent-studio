import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './client'

export const secretsQuery = queryOptions({
  queryKey: ['secrets'],
  queryFn: () => unwrap(api.GET('/v1/secrets')),
})

function useInvalidate() {
  const qc = useQueryClient()
  return () => {
    void qc.invalidateQueries({ queryKey: secretsQuery.queryKey })
    void qc.invalidateQueries({ queryKey: ['tools'] }) // missing_secrets changes
  }
}

export function useCreateSecret() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (body: { name: string; value: string }) => unwrap(api.POST('/v1/secrets', { body })),
    onSettled: done,
  })
}

export function useReplaceSecret() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: ({ name, value }: { name: string; value: string }) =>
      unwrap(api.PUT('/v1/secrets/{name}', { params: { path: { name } }, body: { value } })),
    onSettled: done,
  })
}

export function useDeleteSecret() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (name: string) => unwrap(api.DELETE('/v1/secrets/{name}', { params: { path: { name } } })),
    onSettled: done,
  })
}
