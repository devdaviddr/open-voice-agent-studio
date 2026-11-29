import { useState, type FormEvent } from 'react'
import { CircleCheck, PlugZap, TriangleAlert, Unplug } from 'lucide-react'
import { toast } from 'sonner'
import {
  useDisconnect,
  useSaveObsidian,
  useTestObsidian,
  type ConnectionOut,
  type ObsidianTestOut,
  type ProviderOut,
} from '@/api/connections'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString() : 'never')

/**
 * Settings → Connections → Obsidian (integrations FR-10, FR-13): the address of an Obsidian app
 * running the Local REST API plugin and its API key. The key is write-only: the page only knows
 * whether one is saved. Test calls the plugin's status endpoint with the saved key.
 */
export function ObsidianSection({
  provider: p,
  connection,
  isOwner,
}: {
  provider: ProviderOut
  connection?: ConnectionOut
  isOwner: boolean
}) {
  const save = useSaveObsidian()
  const test = useTestObsidian()
  const disconnect = useDisconnect()
  const [baseUrl, setBaseUrl] = useState(connection?.account ?? '')
  const [apiKey, setApiKey] = useState('')
  const [result, setResult] = useState<ObsidianTestOut | null>(null)
  const headingId = `connection-${p.id}`
  // A first save needs the key; later the key may be left out to keep the saved one.
  const canSave = isOwner && !!baseUrl.trim() && (!!apiKey || !!connection)
  const fail = (e: Error) => toast.error(e.message)

  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate(
      { base_url: baseUrl.trim(), api_key: apiKey || undefined },
      {
        onSuccess: (saved) => {
          setApiKey('')
          setBaseUrl(saved.base_url)
          setResult(null)
          toast.success('Obsidian saved')
        },
        onError: fail,
      },
    )
  }

  function runTest() {
    test.mutate(undefined, { onSuccess: setResult, onError: fail })
  }

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={headingId} className="font-medium">
          {p.title}
        </h3>
        {connection ? (
          <Badge variant="secondary">connected</Badge>
        ) : (
          <Badge variant="outline">not connected</Badge>
        )}
        <a
          href={p.docs_url}
          target="_blank"
          rel="noreferrer"
          className="text-muted-foreground ml-auto text-xs underline underline-offset-2"
        >
          About the Local REST API plugin
        </a>
      </div>

      <p className="text-muted-foreground text-xs">
        In an Obsidian app that stays running, install the community plugin <strong>Local REST API</strong>,
        enable it, and copy its API key from its settings. Tools reach the vault at this address only, even on
        a private network.
      </p>

      {connection && (
        <p className="text-muted-foreground text-xs">
          Vault at <span className="text-foreground font-mono">{connection.account}</span> · saved{' '}
          {when(connection.connected_at)} · last used {when(connection.last_used_at)}
        </p>
      )}

      {result && (
        <p
          role="status"
          className={`flex items-center gap-1.5 text-sm ${result.authenticated ? '' : 'text-destructive'}`}
        >
          {result.authenticated ? (
            <CircleCheck className="size-4" aria-hidden />
          ) : (
            <TriangleAlert className="size-4" aria-hidden />
          )}
          {result.message}
        </p>
      )}

      {isOwner && (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor="obsidian-base-url">Obsidian address</Label>
            <Input
              id="obsidian-base-url"
              type="url"
              autoComplete="off"
              placeholder="https://obsidian-api.example.lan"
              className="font-mono text-xs"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
            />
          </div>
          <div className="flex min-w-48 flex-1 flex-col gap-1.5">
            <Label htmlFor="obsidian-api-key">Obsidian API key</Label>
            <Input
              id="obsidian-api-key"
              type="password"
              autoComplete="off"
              placeholder={connection ? 'Saved. Type to replace it.' : ''}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
          </div>
          <Button type="submit" variant="outline" disabled={!canSave || save.isPending}>
            Save Obsidian
          </Button>
        </form>
      )}

      {isOwner && connection && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" disabled={test.isPending} onClick={runTest}>
            <PlugZap className="size-3.5" /> Test Obsidian
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={disconnect.isPending}
            onClick={() =>
              disconnect.mutate(p.id, {
                onSuccess: () => {
                  setResult(null)
                  setApiKey('')
                  toast.success('Obsidian disconnected')
                },
                onError: fail,
              })
            }
          >
            <Unplug className="size-3.5" /> Disconnect Obsidian
          </Button>
        </div>
      )}
    </section>
  )
}
