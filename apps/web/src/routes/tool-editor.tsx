import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, Loader2, Play, Plus, Save, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { cn } from 'cn'
import {
  toolQuery,
  toolTemplatesQuery,
  useTryTool,
  useUpdateTool,
  type ToolOut,
  type ToolResult,
  type WebhookTool,
} from '@/api/tools'
import {
  PROVIDER_API_HOSTS,
  PROVIDER_TITLES,
  connectionStatus,
  connectionsQuery,
  type ConnectionProvider,
} from '@/api/connections'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import {
  PARAM_NAME,
  fromSchema,
  placeholders,
  toArguments,
  toSchema,
  type ParamRow,
  type ParamType,
} from '@/lib/tool-params'
import { scopeLabel } from '@/lib/connections'

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'] as const
const TYPES: ParamType[] = ['string', 'number', 'integer', 'boolean', 'enum']
const TOOL_NAME = /^[a-z][a-z0-9_]{0,63}$/
const NO_CONNECTION = 'none'

function Field({
  label,
  htmlFor,
  hint,
  children,
}: {
  label: string
  htmlFor?: string
  hint?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {hint && <p className="text-muted-foreground text-xs">{hint}</p>}
    </div>
  )
}

export function ToolEditorPage({ toolId }: { toolId: string }) {
  const { data: tool } = useQuery(toolQuery(toolId))
  if (!tool) return <p className="text-muted-foreground p-8 text-sm">Loading…</p>
  return <ToolForm key={tool.id} tool={tool} />
}

function ToolForm({ tool }: { tool: ToolOut }) {
  const toolId = tool.id
  const update = useUpdateTool(toolId)
  const [def, setDef] = useState<WebhookTool>(tool.definition)
  const [rows, setRows] = useState<ParamRow[]>(() => fromSchema(tool.definition.parameters))
  const [headers, setHeaders] = useState<[string, string][]>(() =>
    Object.entries(tool.definition.headers ?? {}),
  )
  const [dirty, setDirty] = useState(false)

  const set = (patch: Partial<WebhookTool>) => {
    setDef({ ...def, ...patch })
    setDirty(true)
  }
  const setRow = (i: number, patch: Partial<ParamRow>) => {
    setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
    setDirty(true)
  }
  const setHeader = (i: number, k: string, v: string) => {
    setHeaders(headers.map((h, j) => (j === i ? [k, v] : h)))
    setDirty(true)
  }
  const current = (): WebhookTool => ({
    ...def,
    parameters: toSchema(rows),
    headers: Object.fromEntries(headers.filter(([k]) => k.trim())),
  })
  const badParam = rows.find((r) => r.name && !PARAM_NAME.test(r.name))
  const used = placeholders(def.url, def.body, ...headers.map(([, v]) => v))
  const undeclared = used.filter((p) => !p.includes('.') && !rows.some((r) => r.name === p))
  const canSave = dirty && TOOL_NAME.test(def.name) && !badParam

  const save = () =>
    update.mutate(
      { definition: current() },
      {
        onSuccess: () => {
          setDirty(false)
          toast.success('Tool saved')
        },
        onError: (e) => toast.error(e.message),
      },
    )

  return (
    <>
      <header className="flex flex-wrap items-center gap-3 border-b px-8 py-4">
        <Button variant="ghost" size="icon-sm" aria-label="Back to tools" render={<Link to="/tools" />}>
          <ArrowLeft className="size-4" />
        </Button>
        <h1 className="font-mono text-lg font-semibold">{def.name}</h1>
        <ConnectionBadge provider={def.auth?.connection} />
        {tool.missing_secrets.length > 0 && (
          <Badge variant="destructive">
            needs secret {tool.missing_secrets.join(', ')} ·{' '}
            <Link to="/settings" className="underline">
              add
            </Link>
          </Badge>
        )}
        <span className="text-muted-foreground ml-auto text-xs">{dirty ? 'Unsaved changes' : 'Saved'}</span>
        <Button onClick={save} disabled={!canSave || update.isPending}>
          <Save className="size-4" /> Save
        </Button>
      </header>
      <div className="grid gap-6 px-8 py-6 lg:grid-cols-[minmax(0,1fr)_420px]">
        <div className="flex flex-col gap-6">
          {tool.template && (
            <SetupCard
              templateId={tool.template}
              missing={tool.missing_secrets}
              connection={def.auth?.connection}
            />
          )}
          <Card>
            <CardHeader>
              <CardTitle>What it does</CardTitle>
              <CardDescription>
                The agent reads the description to decide when to call the tool.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <Field
                label="Name"
                htmlFor="tool-name"
                hint="lowercase_with_underscores, unique in the workspace"
              >
                <Input
                  id="tool-name"
                  className="font-mono"
                  value={def.name}
                  aria-invalid={!TOOL_NAME.test(def.name)}
                  onChange={(e) => set({ name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') })}
                />
              </Field>
              <Field
                label="When to use it"
                htmlFor="tool-description"
                hint='Write it as guidance, e.g. "Find free appointment slots on a given day. Use before offering times."'
              >
                <Textarea
                  id="tool-description"
                  rows={3}
                  value={def.description}
                  onChange={(e) => set({ description: e.target.value })}
                />
              </Field>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Parameters</CardTitle>
              <CardDescription>
                What the agent fills in. Use them in the request as <code>{'{{name}}'}</code>.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {rows.map((r, i) => (
                <div key={i} className="grid grid-cols-[1fr_8rem_auto_auto] items-start gap-2">
                  <div className="flex flex-col gap-1">
                    <Input
                      aria-label="Parameter name"
                      placeholder="email"
                      className="font-mono"
                      value={r.name}
                      aria-invalid={!!r.name && !PARAM_NAME.test(r.name)}
                      onChange={(e) => setRow(i, { name: e.target.value })}
                    />
                    <Input
                      aria-label={`Description of ${r.name || 'parameter'}`}
                      placeholder="What it is, for the agent"
                      value={r.description}
                      onChange={(e) => setRow(i, { description: e.target.value })}
                    />
                    {r.type === 'enum' && (
                      <Input
                        aria-label={`Choices for ${r.name || 'parameter'}`}
                        placeholder="choices, comma separated"
                        value={r.options.join(', ')}
                        onChange={(e) =>
                          setRow(i, { options: e.target.value.split(',').map((o) => o.trim()) })
                        }
                      />
                    )}
                  </div>
                  <Select value={r.type} onValueChange={(v) => v && setRow(i, { type: v as ParamType })}>
                    <SelectTrigger aria-label={`Type of ${r.name || 'parameter'}`} className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {TYPES.map((t) => (
                        <SelectItem key={t} value={t}>
                          {t}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <label className="flex h-9 items-center gap-1.5 text-xs">
                    <Checkbox checked={r.required} onCheckedChange={(c) => setRow(i, { required: c })} />
                    required
                  </label>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={`Remove ${r.name || 'parameter'}`}
                    onClick={() => {
                      setRows(rows.filter((_, j) => j !== i))
                      setDirty(true)
                    }}
                  >
                    <Trash2 className="size-4" />
                  </Button>
                </div>
              ))}
              {badParam && (
                <p className="text-destructive text-xs">
                  Parameter names use lowercase letters, digits and _.
                </p>
              )}
              <Button
                variant="outline"
                size="sm"
                className="self-start"
                onClick={() => {
                  setRows([
                    ...rows,
                    { name: '', type: 'string', required: true, description: '', options: [] },
                  ])
                  setDirty(true)
                }}
              >
                <Plus className="size-3.5" /> Add parameter
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Request</CardTitle>
              <CardDescription>
                Use <code>{'{{param}}'}</code>, <code>{'{{secrets.NAME}}'}</code> and agent variables such as{' '}
                <code>{'{{caller.name}}'}</code>.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-[7rem_1fr] gap-2">
                <Select
                  value={def.method}
                  onValueChange={(v) => v && set({ method: v as WebhookTool['method'] })}
                >
                  <SelectTrigger aria-label="Method" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {METHODS.map((m) => (
                      <SelectItem key={m} value={m}>
                        {m}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Input
                  aria-label="URL"
                  className="font-mono text-xs"
                  value={def.url}
                  onChange={(e) => set({ url: e.target.value })}
                />
              </div>
              <ConnectionPicker
                value={def.auth?.connection ?? null}
                onChange={(connection) => set({ auth: connection ? { connection } : null })}
              />
              {undeclared.length > 0 && (
                <p className="text-xs text-amber-700 dark:text-amber-400">
                  Not a parameter: {undeclared.map((u) => `{{${u}}}`).join(', ')}. Add it as a parameter, or
                  it will be read from the agent's variables.
                </p>
              )}
              <div className="flex flex-col gap-2">
                <Label>Headers</Label>
                {headers.map(([k, v], i) => (
                  <div key={i} className="grid grid-cols-[12rem_1fr_auto] gap-2">
                    <Input
                      aria-label="Header name"
                      placeholder="Authorization"
                      value={k}
                      onChange={(e) => setHeader(i, e.target.value, v)}
                    />
                    <Input
                      aria-label={`Value of ${k || 'header'}`}
                      placeholder="Bearer {{secrets.API_KEY}}"
                      className="font-mono text-xs"
                      value={v}
                      onChange={(e) => setHeader(i, k, e.target.value)}
                    />
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Remove header ${k}`}
                      onClick={() => {
                        setHeaders(headers.filter((_, j) => j !== i))
                        setDirty(true)
                      }}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                ))}
                <Button
                  variant="outline"
                  size="sm"
                  className="self-start"
                  onClick={() => {
                    setHeaders([...headers, ['', '']])
                    setDirty(true)
                  }}
                >
                  <Plus className="size-3.5" /> Add header
                </Button>
              </div>
              {def.method !== 'GET' && def.method !== 'DELETE' && (
                <Field
                  label="JSON body"
                  htmlFor="tool-body"
                  hint={
                    '"{{email}}" in quotes becomes the value with its type; {{email}} inside text is inserted as text.'
                  }
                >
                  <Textarea
                    id="tool-body"
                    rows={6}
                    className="font-mono text-xs"
                    placeholder={'{"email": "{{email}}", "start": "{{start}}"}'}
                    value={def.body ?? ''}
                    onChange={(e) => set({ body: e.target.value || null })}
                  />
                </Field>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>In a conversation</CardTitle>
              <CardDescription>How the agent behaves around the call.</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <Field
                label="While waiting, say"
                htmlFor="tool-wait"
                hint="Optional, e.g. “Let me check the diary.”"
              >
                <Input
                  id="tool-wait"
                  value={def.wait_message ?? ''}
                  onChange={(e) => set({ wait_message: e.target.value || null })}
                />
              </Field>
              <Field
                label="If it fails, say"
                htmlFor="tool-fail"
                hint="Optional, e.g. “The diary isn't answering, can I take your number?”"
              >
                <Input
                  id="tool-fail"
                  value={def.failure_message ?? ''}
                  onChange={(e) => set({ failure_message: e.target.value || null })}
                />
              </Field>
              <Field label={`Timeout: ${(def.timeout_ms / 1000).toFixed(0)} s`} htmlFor="tool-timeout">
                <Input
                  id="tool-timeout"
                  type="number"
                  min={1}
                  max={30}
                  className="w-24"
                  value={def.timeout_ms / 1000}
                  onChange={(e) =>
                    set({ timeout_ms: Math.min(30, Math.max(1, Number(e.target.value) || 8)) * 1000 })
                  }
                />
              </Field>
              <div className="flex items-center justify-between gap-3">
                <Label htmlFor="tool-confirm" className="flex flex-col items-start gap-0.5">
                  <span>Confirm first</span>
                  <span className="text-muted-foreground text-xs font-normal">
                    The agent reads the details back and only calls after the caller says yes.
                  </span>
                </Label>
                <Switch
                  id="tool-confirm"
                  checked={def.confirm}
                  onCheckedChange={(confirm) => set({ confirm })}
                />
              </div>
            </CardContent>
          </Card>

          <MockCard mock={def.mock ?? null} sample={tool.sample ?? null} onChange={(mock) => set({ mock })} />
        </div>

        <TryPanel toolId={toolId} rows={rows} dirty={dirty} hasSample={!!tool.sample} />
      </div>
    </>
  )
}

/** Setup steps for a tool started from the gallery (spec/tools FR-4). */
function SetupCard({
  templateId,
  missing,
  connection,
}: {
  templateId: string
  missing: string[]
  connection?: ConnectionProvider
}) {
  const { data: templates = [] } = useQuery(toolTemplatesQuery)
  const { data: connections } = useQuery(connectionsQuery)
  const t = templates.find((x) => x.id === templateId)
  if (!t) return null
  const status = connection ? connectionStatus(connections, connection) : null
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          Set up {t.service}: {t.title}
        </CardTitle>
        <CardDescription>
          {t.summary}{' '}
          {t.docs_url && (
            <a href={t.docs_url} target="_blank" rel="noreferrer" className="underline underline-offset-2">
              API docs
            </a>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3 text-sm">
        <ol className="list-decimal space-y-1 pl-5">
          {t.checklist.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        {t.secrets.length > 0 && (
          <ul className="flex flex-col gap-1.5">
            {t.secrets.map((s) => (
              <li key={s.name} className="flex flex-wrap items-baseline gap-2 text-xs">
                <Badge variant={missing.includes(s.name) ? 'destructive' : 'secondary'}>
                  {missing.includes(s.name) ? 'missing' : 'set'}
                </Badge>
                <code>{s.name}</code>
                <span className="text-muted-foreground">{s.how}</span>
              </li>
            ))}
          </ul>
        )}
        {connection && status && (
          <p className="flex flex-wrap items-baseline gap-2 text-xs">
            <Badge variant={status === 'connected' ? 'secondary' : 'destructive'}>
              {status === 'connected' ? 'connected' : status === 'needs_reconnect' ? 'reconnect' : 'missing'}
            </Badge>
            <span>{PROVIDER_TITLES[connection]} connection</span>
            {t.scopes.length > 0 && (
              <span className="text-muted-foreground">needs {t.scopes.map(scopeLabel).join(', ')}</span>
            )}
          </p>
        )}
        {missing.length > 0 && (
          <Link to="/settings" className="self-start text-xs underline underline-offset-2">
            Add secrets in Settings
          </Link>
        )}
      </CardContent>
    </Card>
  )
}

/** A connection the tool signs in with is not usable yet (integrations FR-3, FR-7). */
function ConnectionBadge({ provider }: { provider?: ConnectionProvider }) {
  const { data } = useQuery({ ...connectionsQuery, enabled: !!provider })
  if (!provider || !data) return null
  const status = connectionStatus(data, provider)
  if (status === 'connected') return null
  return (
    <Badge variant="destructive">
      {PROVIDER_TITLES[provider]} {status === 'needs_reconnect' ? 'needs reconnecting' : 'not connected'} ·{' '}
      <Link to="/settings" hash="connections" className="underline">
        connect
      </Link>
    </Badge>
  )
}

/** Choose the workspace connection the tool signs in with (integrations FR-4, FR-7). */
function ConnectionPicker({
  value,
  onChange,
}: {
  value: ConnectionProvider | null
  onChange: (provider: ConnectionProvider | null) => void
}) {
  const { data } = useQuery(connectionsQuery)
  const providers = data?.providers ?? []
  const label = (p: ConnectionProvider) => {
    const status = connectionStatus(data, p)
    const account = data?.connections.find((c) => c.provider === p)?.account
    if (status === 'connected') return `${PROVIDER_TITLES[p]}${account ? ` (${account})` : ''}`
    return `${PROVIDER_TITLES[p]} (${status === 'needs_reconnect' ? 'needs reconnecting' : 'not connected'})`
  }
  return (
    <Field
      label="Sign in with"
      htmlFor="tool-connection"
      hint={
        value ? (
          <>
            The {PROVIDER_TITLES[value]} connection adds the Authorization header at call time;{' '}
            {value === 'obsidian'
              ? 'the URL should start with {{connection.base_url}} (the address saved in Settings; no other host is allowed) and take note paths from a note_path parameter.'
              : `the URL must be on ${PROVIDER_API_HOSTS[value]} over https.`}{' '}
            <Link to="/settings" hash="connections" className="underline underline-offset-2">
              Settings → Connections
            </Link>
          </>
        ) : (
          'No connection: use secrets in headers if the service needs a key.'
        )
      }
    >
      <Select
        value={value ?? NO_CONNECTION}
        onValueChange={(v) => onChange(!v || v === NO_CONNECTION ? null : (v as ConnectionProvider))}
      >
        <SelectTrigger id="tool-connection" aria-label="Sign in with" className="w-full">
          <SelectValue>
            {(v: string | null) =>
              !v || v === NO_CONNECTION ? 'No connection' : label(v as ConnectionProvider)
            }
          </SelectValue>
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={NO_CONNECTION}>No connection</SelectItem>
          {providers.map((p) => (
            <SelectItem key={p.id} value={p.id}>
              {label(p.id)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )
}

/** A canned response used instead of the real call in console tests (spec/tools FR-10). */
function MockCard({
  mock,
  sample,
  onChange,
}: {
  mock: WebhookTool['mock']
  sample: ToolOut['sample']
  onChange: (mock: WebhookTool['mock']) => void
}) {
  const current = mock ?? { enabled: false, status: 200, body: null }
  const [text, setText] = useState(() => JSON.stringify(current.body ?? {}, null, 2))
  const [error, setError] = useState<string | null>(null)
  const setBody = (value: string) => {
    setText(value)
    try {
      onChange({ ...current, body: JSON.parse(value) })
      setError(null)
    } catch {
      setError('Not valid JSON yet.')
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Mock response</CardTitle>
        <CardDescription>
          While on, console tests get this response and the service is never called. Real callers are not
          affected.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-center justify-between gap-3">
          <Label htmlFor="tool-mock">Use the mock in console tests</Label>
          <Switch
            id="tool-mock"
            checked={current.enabled}
            onCheckedChange={(enabled) => onChange({ ...current, enabled })}
          />
        </div>
        <Field label="Status" htmlFor="tool-mock-status">
          <Input
            id="tool-mock-status"
            type="number"
            min={100}
            max={599}
            className="w-24"
            value={current.status}
            onChange={(e) => onChange({ ...current, status: Number(e.target.value) || 200 })}
          />
        </Field>
        <Field label="Body (JSON)" htmlFor="tool-mock-body" hint={error ?? undefined}>
          <Textarea
            id="tool-mock-body"
            rows={6}
            className="font-mono text-xs"
            value={text}
            aria-invalid={!!error}
            onChange={(e) => setBody(e.target.value)}
          />
        </Field>
        {sample && (
          <Button
            variant="outline"
            size="sm"
            className="self-start"
            onClick={() => {
              setText(JSON.stringify(sample.body ?? {}, null, 2))
              setError(null)
              onChange({ ...current, status: sample.status, body: sample.body })
            }}
          >
            Use the kept sample
          </Button>
        )}
      </CardContent>
    </Card>
  )
}

function TryPanel({
  toolId,
  rows,
  dirty,
  hasSample,
}: {
  toolId: string
  rows: ParamRow[]
  dirty: boolean
  hasSample: boolean
}) {
  const run = useTryTool(toolId)
  const update = useUpdateTool(toolId)
  const [values, setValues] = useState<Record<string, string>>({})
  const [result, setResult] = useState<ToolResult | null>(null)
  const go = () =>
    run.mutate(
      { arguments: toArguments(rows, values) },
      { onSuccess: setResult, onError: (e) => toast.error(e.message) },
    )
  return (
    <Card className="self-start lg:sticky lg:top-4">
      <CardHeader>
        <CardTitle>Try it</CardTitle>
        <CardDescription>
          Calls the service for real with these values{dirty ? ' (save first to try your changes)' : ''}.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {rows.filter((r) => r.name).length === 0 && (
          <p className="text-muted-foreground text-xs">No parameters.</p>
        )}
        {rows
          .filter((r) => r.name)
          .map((r) => (
            <Field key={r.name} label={`${r.name}${r.required ? ' *' : ''}`} htmlFor={`try-${r.name}`}>
              {r.type === 'enum' || r.type === 'boolean' ? (
                <Select
                  value={values[r.name] ?? ''}
                  onValueChange={(v) => setValues({ ...values, [r.name]: String(v ?? '') })}
                >
                  <SelectTrigger id={`try-${r.name}`} className="w-full">
                    <SelectValue placeholder="choose" />
                  </SelectTrigger>
                  <SelectContent>
                    {(r.type === 'boolean' ? ['true', 'false'] : r.options.filter(Boolean)).map((o) => (
                      <SelectItem key={o} value={o}>
                        {o}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <Input
                  id={`try-${r.name}`}
                  type={r.type === 'string' ? 'text' : 'number'}
                  value={values[r.name] ?? ''}
                  onChange={(e) => setValues({ ...values, [r.name]: e.target.value })}
                />
              )}
            </Field>
          ))}
        <Button onClick={go} disabled={run.isPending || dirty}>
          {run.isPending ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />} Run
        </Button>
        {result && (
          <div className="flex flex-col gap-2 text-xs" aria-live="polite">
            <div className="flex items-center gap-2">
              <Badge variant={result.ok ? 'secondary' : 'destructive'}>{String(result.status)}</Badge>
              <span className="text-muted-foreground tabular-nums">{result.latency_ms} ms</span>
              {result.truncated && <Badge variant="outline">cut at 1 MB</Badge>}
              {typeof result.status === 'number' && (
                <Button
                  size="xs"
                  variant="outline"
                  className="ml-auto"
                  onClick={() =>
                    update.mutate(
                      { sample: { status: result.status as number, body: result.body } },
                      { onSuccess: () => toast.success('Kept as the sample response') },
                    )
                  }
                >
                  {hasSample ? 'Replace sample' : 'Keep as sample'}
                </Button>
              )}
            </div>
            {result.error && <p className="text-destructive">{result.error}</p>}
            <details>
              <summary className="text-muted-foreground cursor-pointer">Request (secrets hidden)</summary>
              <pre className="bg-muted mt-1 overflow-x-auto rounded p-2 whitespace-pre-wrap">
                {[
                  `${result.request.method} ${result.request.url}`,
                  ...Object.entries(result.request.headers).map(([k, v]) => `${k}: ${v}`),
                  result.request.body ? `\n${result.request.body}` : '',
                ].join('\n')}
              </pre>
            </details>
            <pre className={cn('bg-muted max-h-96 overflow-auto rounded p-2 whitespace-pre-wrap')}>
              {typeof result.body === 'string' ? result.body : JSON.stringify(result.body, null, 2)}
            </pre>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
