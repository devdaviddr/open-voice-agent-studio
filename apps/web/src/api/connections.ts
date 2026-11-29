import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import type {
  ConnectionOut,
  ConnectionsOut,
  OAuthAppOut,
  ObsidianOut,
  ObsidianTestOut,
  ProviderOut,
  ToolAuth,
} from '@/gen/api'
import { api, unwrap } from './client'

export type { ConnectionOut, ConnectionsOut, OAuthAppOut, ObsidianOut, ObsidianTestOut, ProviderOut }
export type ConnectionProvider = ToolAuth['connection']

/** Display names, for places that only have a provider id (tool editor, proposals). */
export const PROVIDER_TITLES: Record<ConnectionProvider, string> = {
  google: 'Google',
  notion: 'Notion',
  obsidian: 'Obsidian',
}

/** A provider id the API sent, if it is one the studio knows (proposals, events). */
export function isConnectionProvider(x: unknown): x is ConnectionProvider {
  return typeof x === 'string' && Object.hasOwn(PROVIDER_TITLES, x)
}

/**
 * The API hosts a connected tool may call (FR-4, the host lock; defaults of the API settings).
 * Obsidian's is the address its owner saved (FR-11), so there is no fixed host to show.
 */
export const PROVIDER_API_HOSTS: Record<ConnectionProvider, string> = {
  google: '*.googleapis.com',
  notion: 'api.notion.com',
  obsidian: 'the address saved in Settings → Connections',
}

export const connectionsQuery = queryOptions({
  queryKey: ['connections'],
  queryFn: () => unwrap(api.GET('/v1/connections')),
})

/** "connected", "needs_reconnect" or "not_connected" for one provider. */
export function connectionStatus(data: ConnectionsOut | undefined, provider: ConnectionProvider) {
  const c = data?.connections.find((x) => x.provider === provider)
  return c ? (c.status as 'connected' | 'needs_reconnect') : 'not_connected'
}

function useInvalidate() {
  const qc = useQueryClient()
  return () => void qc.invalidateQueries({ queryKey: connectionsQuery.queryKey })
}

/** Save the workspace's own OAuth client (integrations FR-1). Omit the secret to keep it. */
export function useSaveOAuthApp() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: ({
      provider,
      client_id,
      client_secret,
    }: {
      provider: ConnectionProvider
      client_id: string
      client_secret?: string
    }) =>
      unwrap(
        api.PUT('/v1/connections/apps/{provider}', {
          params: { path: { provider } },
          body: client_secret ? { client_id, client_secret } : { client_id },
        }),
      ),
    onSettled: done,
  })
}

/** Begin the sign-in (FR-2): the API answers with the provider's authorize URL to open. */
export function useStartConnection() {
  return useMutation({
    mutationFn: (provider: ConnectionProvider) =>
      unwrap(api.POST('/v1/connections/{provider}/start', { params: { path: { provider } } })),
    onSuccess: ({ authorize_url }) => window.location.assign(authorize_url),
  })
}

export function useDisconnect() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: (provider: ConnectionProvider) =>
      unwrap(api.DELETE('/v1/connections/{provider}', { params: { path: { provider } } })),
    onSettled: done,
  })
}

/** Save Obsidian's address and API key (integrations FR-10). Omit the key to keep it. */
export function useSaveObsidian() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: ({ base_url, api_key }: { base_url: string; api_key?: string }) =>
      unwrap(api.PUT('/v1/connections/obsidian', { body: api_key ? { base_url, api_key } : { base_url } })),
    onSettled: done,
  })
}

/** Call the plugin's status endpoint with the saved key (FR-10). */
export function useTestObsidian() {
  const done = useInvalidate()
  return useMutation({
    mutationFn: () => unwrap(api.POST('/v1/connections/obsidian/test')),
    onSettled: done,
  })
}
