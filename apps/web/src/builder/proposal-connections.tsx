import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { Plug } from 'lucide-react'
import { toast } from 'sonner'
import { meQuery } from '@/api/auth'
import {
  PROVIDER_TITLES,
  connectionStatus,
  connectionsQuery,
  useStartConnection,
  type ConnectionProvider,
} from '@/api/connections'
import { Button } from '@/components/ui/button'

/**
 * What a proposal's tools still need connected, with Connect for the owner (integrations FR-9).
 * The list follows Settings live: a provider connected since the proposal was made drops out.
 * Connect starts the sign-in straight away when the OAuth app is saved, else opens Settings →
 * Connections to set it up first. The sign-in itself always happens in the person's browser.
 */
export function ProposalConnections({ needs }: { needs: ConnectionProvider[] }) {
  const { data: me } = useQuery(meQuery)
  const { data: connections } = useQuery({ ...connectionsQuery, enabled: needs.length > 0 })
  const start = useStartConnection()
  const navigate = useNavigate()
  const pending = needs.filter((p) => connectionStatus(connections, p) !== 'connected')
  if (pending.length === 0) return null
  const isOwner = me?.role === 'owner'
  const isMember = !!me && !isOwner

  const connect = (p: ConnectionProvider) => {
    const app = connections?.apps.find((a) => a.provider === p)
    if (app?.client_secret.set) start.mutate(p, { onError: (e) => toast.error(e.message) })
    else void navigate({ to: '/settings', hash: 'connections' })
  }

  return (
    <div className="mb-2 flex flex-col gap-1.5" role="status">
      {pending.map((p) => (
        <div key={p} className="flex flex-wrap items-center gap-2">
          <span className="flex-1">
            {PROVIDER_TITLES[p]}{' '}
            {connectionStatus(connections, p) === 'needs_reconnect'
              ? 'needs reconnecting.'
              : 'is not connected yet.'}
            {isMember && ' Ask the workspace owner to connect it in Settings → Connections.'}
          </span>
          {isOwner && (
            <Button size="xs" variant="outline" disabled={start.isPending} onClick={() => connect(p)}>
              <Plug className="size-3" /> Connect {PROVIDER_TITLES[p]}
            </Button>
          )}
        </div>
      ))}
    </div>
  )
}
