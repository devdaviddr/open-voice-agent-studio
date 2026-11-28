import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { CircleAlert } from 'lucide-react'
import type { BuiltinToolRef, WorkspaceToolRef } from '@/gen/agent-spec'
import { toolsQuery } from '@/api/tools'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { useBuilder } from './store'

type Ref = BuiltinToolRef | WorkspaceToolRef
const key = (r: Ref) => (r.kind === 'builtin' ? `builtin:${r.name}` : r.tool_id)

/** Attach workspace tools to the agent (spec/tools FR-6). */
export function ToolsSection() {
  const { data: tools = [] } = useQuery(toolsQuery)
  const attached = useBuilder((s) => s.meta.tools)
  const update = useBuilder((s) => s.updateMeta)
  const ids = new Set(attached.filter((r) => r.kind === 'workspace').map((r) => r.tool_id))
  const missing = attached.filter(
    (r): r is WorkspaceToolRef => r.kind === 'workspace' && !tools.some((t) => t.id === r.tool_id),
  )
  const toggle = (id: string, on: boolean) =>
    update((m) => ({
      ...m,
      tools: on
        ? [...m.tools, { kind: 'workspace' as const, tool_id: id }]
        : m.tools.filter((r) => r.kind !== 'workspace' || r.tool_id !== id),
    }))
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="text-muted-foreground mb-1.5 text-xs">Tools</legend>
      {tools.length === 0 && (
        <p className="text-muted-foreground text-[11px]">
          No tools yet.{' '}
          <Link to="/tools" className="underline underline-offset-2">
            Create one
          </Link>{' '}
          so the agent can call your services.
        </p>
      )}
      {tools.map((t) => (
        <label key={t.id} className="flex items-center gap-2 text-xs">
          <Checkbox checked={ids.has(t.id)} onCheckedChange={(on) => toggle(t.id, on)} />
          <span className="min-w-0 flex-1 truncate font-mono">{t.definition.name}</span>
          {t.definition.mock?.enabled && <Badge variant="outline">mock</Badge>}
          {t.missing_secrets.length > 0 && <Badge variant="destructive">needs secret</Badge>}
        </label>
      ))}
      {missing.map((r) => (
        <div key={r.tool_id} className="text-destructive flex items-center gap-2 text-xs">
          <CircleAlert className="size-3.5 shrink-0" />
          <span className="flex-1">A deleted tool is still attached.</span>
          <Button variant="link" size="xs" onClick={() => toggle(r.tool_id, false)}>
            Detach
          </Button>
        </div>
      ))}
    </fieldset>
  )
}

/** Per Agent step: which of the agent's tools (built-in and workspace) it may use. */
export function StepTools({
  value,
  onChange,
}: {
  value: Ref[] | null | undefined
  onChange: (patch: Record<string, unknown>) => void
}) {
  const { data: tools = [] } = useQuery(toolsQuery)
  const attached = useBuilder((s) => s.meta.tools)
  if (attached.length === 0) return null
  const name = (r: Ref) =>
    r.kind === 'builtin' ? r.name : (tools.find((t) => t.id === r.tool_id)?.definition.name ?? 'deleted tool')
  const chosen = value ? new Set(value.map(key)) : null
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="text-muted-foreground mb-1.5 text-xs">Tools in this step</legend>
      <label className="flex items-center gap-2 text-xs">
        <Checkbox
          checked={chosen === null}
          onCheckedChange={(all) => onChange({ tools: all ? null : [...attached] })}
        />
        All the agent's tools
      </label>
      {chosen &&
        attached.map((r) => (
          <label key={key(r)} className="flex items-center gap-2 pl-5 text-xs">
            <Checkbox
              checked={chosen.has(key(r))}
              onCheckedChange={(on) =>
                onChange({
                  tools: on ? [...(value ?? []), r] : (value ?? []).filter((x) => key(x) !== key(r)),
                })
              }
            />
            <span className="truncate font-mono">{name(r)}</span>
          </label>
        ))}
    </fieldset>
  )
}
