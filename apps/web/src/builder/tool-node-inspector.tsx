import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Plus, Trash2 } from 'lucide-react'
import { toolsQuery } from '@/api/tools'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { jsonPaths } from '@/lib/json-paths'
import type { FlowNode } from './convert'
import { useBuilder } from './store'

type ToolNode = Extract<FlowNode, { type: 'tool_call' }>

/** Tool call node (spec/tools FR-7): which tool, arguments as expressions, result into variables. */
export function ToolNodeInspector({
  node,
  set,
}: {
  node: ToolNode
  set: (patch: Record<string, unknown>) => void
}) {
  const { data: tools = [] } = useQuery(toolsQuery)
  const variables = useBuilder((s) => s.meta.variables)
  const toolId = node.data.tool.kind === 'workspace' ? node.data.tool.tool_id : ''
  const tool = tools.find((t) => t.id === toolId)
  const params = Object.entries(
    (tool?.definition.parameters as { properties?: Record<string, { description?: string }> } | undefined)
      ?.properties ?? {},
  )
  const required = new Set(
    (tool?.definition.parameters as { required?: string[] } | undefined)?.required ?? [],
  )
  const paths = tool?.sample ? jsonPaths(tool.sample.body) : []
  const map = Object.entries(node.data.result_map)
  const setMap = (entries: [string, string][]) => set({ result_map: Object.fromEntries(entries) })

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="tool-node-tool" className="text-muted-foreground text-xs">
          Tool
        </Label>
        <Select
          value={toolId}
          onValueChange={(v) =>
            v && set({ tool: { kind: 'workspace', tool_id: v }, args: {}, result_map: {} })
          }
        >
          <SelectTrigger id="tool-node-tool" className="w-full">
            <SelectValue placeholder="Choose a tool" />
          </SelectTrigger>
          <SelectContent>
            {tools.map((t) => (
              <SelectItem key={t.id} value={t.id}>
                {t.definition.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {tools.length === 0 && (
          <p className="text-muted-foreground text-[11px]">
            <Link to="/tools" className="underline underline-offset-2">
              Create a tool
            </Link>{' '}
            first.
          </p>
        )}
      </div>

      {tool && (
        <fieldset className="flex flex-col gap-2">
          <legend className="text-muted-foreground mb-1 text-xs">Arguments</legend>
          {params.length === 0 && <p className="text-muted-foreground text-[11px]">This tool takes none.</p>}
          {params.map(([name, p]) => (
            <div key={name} className="flex flex-col gap-1">
              <Label htmlFor={`arg-${name}`} className="font-mono text-xs">
                {name}
                {required.has(name) ? ' *' : ''}
              </Label>
              <Input
                id={`arg-${name}`}
                className="font-mono text-xs"
                placeholder={p.description || 'caller.email or "fixed text"'}
                value={node.data.args[name] ?? ''}
                onChange={(e) => {
                  const args = { ...node.data.args, [name]: e.target.value }
                  if (!e.target.value) delete args[name]
                  set({ args })
                }}
              />
            </div>
          ))}
          {params.length > 0 && (
            <p className="text-muted-foreground text-[11px]">
              Expressions over variables, e.g. <code>caller.email</code>, or text in quotes.
            </p>
          )}
        </fieldset>
      )}

      {tool && (
        <fieldset className="flex flex-col gap-2">
          <legend className="text-muted-foreground mb-1 text-xs">Save from the response</legend>
          {map.map(([variable, path], i) => (
            <div key={i} className="grid grid-cols-[1fr_1fr_auto] gap-1.5">
              <Select
                value={variable}
                onValueChange={(v) => v && setMap(map.map((m, j) => (j === i ? [String(v), m[1]] : m)))}
              >
                <SelectTrigger aria-label="Variable" className="w-full text-xs">
                  <SelectValue placeholder="variable" />
                </SelectTrigger>
                <SelectContent>
                  {variables.map((v) => (
                    <SelectItem key={v.name} value={v.name}>
                      {v.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Input
                aria-label={`Response path for ${variable || 'variable'}`}
                className="font-mono text-xs"
                list="tool-node-paths"
                placeholder="$.slots[0].start"
                value={path}
                onChange={(e) => setMap(map.map((m, j) => (j === i ? [m[0], e.target.value] : m)))}
              />
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`Remove ${variable || 'mapping'}`}
                onClick={() => setMap(map.filter((_, j) => j !== i))}
              >
                <Trash2 className="size-4" />
              </Button>
            </div>
          ))}
          <datalist id="tool-node-paths">
            {paths.map((p) => (
              <option key={p} value={p} />
            ))}
          </datalist>
          <Button
            variant="outline"
            size="sm"
            className="self-start"
            disabled={variables.length === 0}
            onClick={() => setMap([...map, ['', paths[0] ?? '$.']])}
          >
            <Plus className="size-3.5" /> Save a field
          </Button>
          <p className="text-muted-foreground text-[11px]">
            {paths.length
              ? 'Paths are suggested from the tool’s kept sample.'
              : 'Try the tool and keep a sample to get path suggestions.'}
          </p>
        </fieldset>
      )}

      <p className="text-muted-foreground border-t pt-3 text-[11px]">
        After the call, <code>tool.ok</code> and <code>tool.status</code> are set. Route with an edge whose
        expression is <code>tool.ok</code> and an <code>else</code> edge for failures.
      </p>
    </div>
  )
}
