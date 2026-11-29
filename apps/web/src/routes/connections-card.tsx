import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link2, Plug, RefreshCw, Unplug } from 'lucide-react'
import { toast } from 'sonner'
import {
  connectionsQuery,
  connectionStatus,
  useDisconnect,
  useSaveOAuthApp,
  useStartConnection,
  type ConnectionOut,
  type ConnectionProvider,
  type OAuthAppOut,
  type ProviderOut,
} from '@/api/connections'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { grantedServices, scopeLabel, type ConnectionNotice } from '@/lib/connections'
import { ObsidianSection } from './obsidian-connection'

const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString() : 'never')

/**
 * Settings → Connections (integrations FR-1–FR-3, FR-7, FR-13): each OAuth provider's own app,
 * with the redirect URI to register, and Connect / Reconnect / Disconnect; Obsidian's address and
 * API key with Test. Secrets, tokens and keys are never shown; they are write-only.
 */
export function ConnectionsCard({ isOwner, notice }: { isOwner: boolean; notice?: ConnectionNotice }) {
  const { data, error } = useQuery(connectionsQuery)
  return (
    <Card id="connections">
      <CardHeader>
        <CardTitle>Connections</CardTitle>
        <CardDescription>
          Sign in to Google and Notion once for the workspace, through your own OAuth apps, and connect an
          Obsidian vault with its Local REST API key. Tools that use a connection get its access
          automatically; tokens and keys never leave the server.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {error && <p className="text-destructive text-sm">Could not load connections: {error.message}</p>}
        {data && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="oauth-redirect-uri">Redirect URI</Label>
            <Input id="oauth-redirect-uri" readOnly className="font-mono text-xs" value={data.redirect_uri} />
            <p className="text-muted-foreground text-xs">
              Register this as the authorized redirect URI in each provider's OAuth app.
            </p>
          </div>
        )}
        {data?.providers.map((p) =>
          p.kind === 'key' ? (
            <ObsidianSection
              key={p.id}
              provider={p}
              connection={data.connections.find((c) => c.provider === p.id)}
              isOwner={isOwner}
            />
          ) : (
            <ProviderSection
              key={p.id}
              provider={p}
              app={data.apps.find((a) => a.provider === p.id)}
              connection={data.connections.find((c) => c.provider === p.id)}
              status={connectionStatus(data, p.id)}
              isOwner={isOwner}
              error={notice?.provider === p.id ? notice.error : undefined}
            />
          ),
        )}
        {!isOwner && (
          <p className="text-muted-foreground text-sm">
            Only the workspace owner can set up or change connections.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

function ProviderSection({
  provider: p,
  app,
  connection,
  status,
  isOwner,
  error,
}: {
  provider: ProviderOut
  app?: OAuthAppOut
  connection?: ConnectionOut
  status: ReturnType<typeof connectionStatus>
  isOwner: boolean
  error?: string
}) {
  const save = useSaveOAuthApp()
  const start = useStartConnection()
  const disconnect = useDisconnect()
  const [clientId, setClientId] = useState(app?.client_id ?? '')
  const [secret, setSecret] = useState('')
  const headingId = `connection-${p.id}`
  const ready = !!app?.client_secret.set
  // The secret is write-only, so a save always sends one (a new client ID needs its secret too).
  const canSave = isOwner && !!clientId.trim() && !!secret
  const fail = (e: Error) => toast.error(e.message)

  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate(
      { provider: p.id, client_id: clientId.trim(), client_secret: secret || undefined },
      {
        onSuccess: () => {
          setSecret('')
          toast.success(`${p.title} OAuth app saved`)
        },
        onError: fail,
      },
    )
  }

  const connect = (id: ConnectionProvider) => start.mutate(id, { onError: fail })

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={headingId} className="font-medium">
          {p.title}
        </h3>
        {status === 'connected' && <Badge variant="secondary">connected</Badge>}
        {status === 'needs_reconnect' && <Badge variant="destructive">needs reconnecting</Badge>}
        {status === 'not_connected' && <Badge variant="outline">not connected</Badge>}
        <a
          href={p.docs_url}
          target="_blank"
          rel="noreferrer"
          className="text-muted-foreground ml-auto text-xs underline underline-offset-2"
        >
          How to create the OAuth app
        </a>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {connection && (
        <div className="flex flex-col gap-1 text-sm">
          <p>
            Connected as <span className="font-medium">{connection.account || 'unknown account'}</span>
            {grantedServices(connection.scopes) && ` (${grantedServices(connection.scopes)})`}
          </p>
          {status === 'needs_reconnect' && (
            <p className="text-destructive text-xs">
              {p.title} stopped accepting this sign-in. Reconnect to keep its tools working.
            </p>
          )}
          <p className="text-muted-foreground text-xs">
            connected {when(connection.connected_at)} · last used {when(connection.last_used_at)}
            {connection.scopes.length > 0 && ` · ${connection.scopes.map(scopeLabel).join(', ')}`}
          </p>
        </div>
      )}

      {isOwner ? (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor={`${p.id}-client-id`}>{p.title} client ID</Label>
            <Input
              id={`${p.id}-client-id`}
              autoComplete="off"
              className="font-mono text-xs"
              value={clientId}
              onChange={(e) => setClientId(e.target.value)}
            />
          </div>
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor={`${p.id}-client-secret`}>{p.title} client secret</Label>
            <Input
              id={`${p.id}-client-secret`}
              type="password"
              autoComplete="off"
              placeholder={app?.client_secret.set ? 'Saved. Type to replace it.' : ''}
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
            />
          </div>
          <Button type="submit" variant="outline" disabled={!canSave || save.isPending}>
            Save {p.title} app
          </Button>
        </form>
      ) : (
        app && (
          <p className="text-muted-foreground text-xs">
            OAuth client <code>{app.client_id}</code> · updated {when(app.updated_at)}
          </p>
        )
      )}

      {isOwner && (
        <div className="flex flex-wrap items-center gap-2">
          {connection ? (
            <Button
              size="sm"
              variant={status === 'needs_reconnect' ? 'default' : 'outline'}
              disabled={!ready || start.isPending}
              onClick={() => connect(p.id)}
            >
              <RefreshCw className="size-3.5" /> Reconnect {p.title}
            </Button>
          ) : (
            <Button size="sm" disabled={!ready || start.isPending} onClick={() => connect(p.id)}>
              <Plug className="size-3.5" /> Connect {p.title}
            </Button>
          )}
          {connection && (
            <Button
              size="sm"
              variant="ghost"
              disabled={disconnect.isPending}
              onClick={() =>
                disconnect.mutate(p.id, {
                  onSuccess: () => toast.success(`${p.title} disconnected`),
                  onError: fail,
                })
              }
            >
              <Unplug className="size-3.5" /> Disconnect {p.title}
            </Button>
          )}
          {!ready && (
            <span className="text-muted-foreground flex items-center gap-1 text-xs">
              <Link2 className="size-3" /> Save the client ID and secret first.
            </span>
          )}
        </div>
      )}
    </section>
  )
}
