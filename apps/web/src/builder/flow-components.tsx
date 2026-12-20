import { createContext, memo, useContext } from 'react'
import {
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
  getSmoothStepPath,
  Handle,
  useInternalNode,
  Position,
  type EdgeProps,
  type NodeProps,
} from '@xyflow/react'
import {
  Braces,
  CircleAlert,
  CircleStop,
  GitBranch,
  MessageSquareText,
  Play,
  Sparkles,
  StickyNote,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { cn } from 'cn'
import { toolsQuery } from '@/api/tools'
import type { FlowEdge, FlowNode, NodeKind } from './convert'
import { useShallow } from 'zustand/react/shallow'
import { useCall } from './call-store'
import { useBuilder } from './store'
import type { Phase } from './activity'

export const PHASE_LABEL: Record<Phase, string> = {
  waiting: 'your turn',
  listening: 'listening',
  thinking: 'thinking',
  speaking: 'speaking',
  tool: 'looking up',
}

const PHASE_TEXT: Record<Phase, string> = {
  waiting: 'text-emerald-600 dark:text-emerald-400',
  listening: 'text-rose-600 dark:text-rose-400',
  thinking: 'text-violet-600 dark:text-violet-400',
  speaking: 'text-sky-600 dark:text-sky-400',
  tool: 'text-amber-600 dark:text-amber-400',
}

/** What the active node is doing, in its header (MVP FR-24). */
function PhaseBadge({ phase, tool }: { phase: Phase; tool?: string | null }) {
  const text = phase === 'tool' && tool ? `calling ${tool}` : PHASE_LABEL[phase]
  return (
    <span
      className={cn('ml-auto flex items-center gap-1 text-[10px] font-medium', PHASE_TEXT[phase])}
      role="status"
      aria-label={`Active in test: ${text}`}
    >
      {phase === 'speaking' ? (
        <span className="ovas-bars" aria-hidden>
          <span />
          <span />
          <span />
        </span>
      ) : phase === 'thinking' || phase === 'tool' ? (
        <span className="ovas-dots tracking-tighter" aria-hidden>
          <span>●</span>
          <span>●</span>
          <span>●</span>
        </span>
      ) : (
        <span
          className={cn(
            'size-2 rounded-full',
            phase === 'listening' ? 'animate-pulse bg-rose-500' : 'bg-emerald-500',
          )}
          aria-hidden
        />
      )}
      {text}
    </span>
  )
}

/** True inside read-only canvases (version view): hide the live draft's problems. */
export const ReadOnlyCanvas = createContext(false)

/**
 * True inside the demo stage's flow (demo-stage FR-12): read-only like a version view, but it keeps
 * the live activity (active step, fired edges, visited trail) and hides the draft's problems.
 */
export const StageCanvas = createContext(false)

export const KINDS: Record<NodeKind, { name: string; icon: LucideIcon; tint: string; hint: string }> = {
  start: {
    name: 'Start',
    icon: Play,
    tint: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-400',
    hint: 'First message and initial variables',
  },
  agent_step: {
    name: 'Agent step',
    icon: MessageSquareText,
    tint: 'bg-sky-500/15 text-sky-700 dark:text-sky-400',
    hint: 'A conversation step with its own prompt',
  },
  extract: {
    name: 'Extract',
    icon: Braces,
    tint: 'bg-violet-500/15 text-violet-700 dark:text-violet-400',
    hint: 'Collect variables from the conversation',
  },
  router: {
    name: 'Router',
    icon: GitBranch,
    tint: 'bg-amber-500/15 text-amber-700 dark:text-amber-400',
    hint: 'Branch on conditions without speaking',
  },
  end: {
    name: 'End',
    icon: CircleStop,
    tint: 'bg-rose-500/15 text-rose-700 dark:text-rose-400',
    hint: 'Say goodbye and tag the outcome',
  },
  tool_call: {
    name: 'Tool call',
    icon: Wrench,
    tint: 'bg-orange-500/15 text-orange-700 dark:text-orange-400',
    hint: 'Call one of your tools at this point',
  },
  note: {
    name: 'Note',
    icon: StickyNote,
    tint: 'bg-yellow-500/20 text-yellow-800 dark:text-yellow-300',
    hint: 'A comment on the canvas',
  },
}

function Chips({ items, mono }: { items?: string[] | null; mono?: boolean }) {
  if (!items?.length) return null
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((t) => (
        <span
          key={t}
          className={cn(
            'bg-muted text-muted-foreground rounded px-1.5 py-0.5 text-[10px]',
            mono && 'font-mono',
          )}
        >
          {t}
        </span>
      ))}
    </div>
  )
}

function summary(node: FlowNode): { title: string; body?: string; chips?: string[] } {
  switch (node.type) {
    case 'start':
      return { title: 'Start', body: node.data.first_message ?? 'Uses the agent’s first message' }
    case 'agent_step':
      return { title: node.data.label, body: node.data.prompt || 'No step prompt yet' }
    case 'extract':
      return { title: node.data.label, body: node.data.instructions || undefined, chips: node.data.outputs }
    case 'router':
      return { title: node.data.label }
    case 'tool_call':
      return {
        title: node.data.label,
        chips: Object.keys(node.data.result_map).map((v) => `→ ${v}`),
      }
    case 'end':
      return {
        title: node.data.label,
        body: node.data.message ?? undefined,
        chips: [`outcome: ${node.data.outcome}`],
      }
    default:
      return { title: '' }
  }
}

export const FlowNodeView = memo(function FlowNodeView(props: NodeProps<FlowNode>) {
  const { id, type, selected } = props
  const node = props as unknown as FlowNode
  const readOnly = useContext(ReadOnlyCanvas)
  const onStage = useContext(StageCanvas)
  // Pointing at a line of the call highlights its step (FR-13).
  const highlighted = useCall((s) => onStage && s.highlight === id)
  const issues = useBuilder(
    useShallow((s) => (readOnly || onStage ? [] : s.issues.filter((i) => i.node_id === id))),
  )
  const phase = useBuilder((s) => (!readOnly && s.activity.nodeId === id ? s.activity.phase : null))
  const tool = useBuilder((s) => (!readOnly && s.activity.nodeId === id ? s.activity.tool : null))
  // On the stage the call's own record decides: the step it is in stays marked after the call ends,
  // and the trail behind it is lit (the flow layout).
  const visited = useBuilder((s) => !readOnly && !onStage && s.activity.visitedNodes.includes(id))
  const current = useCall((s) => onStage && s.stage.node === id)
  const trailed = useCall((s) => onStage && s.stage.ticker.some((t) => t.kind === 'step' && t.nodeId === id))
  const k = KINDS[type as NodeKind]
  const Icon = k.icon
  if (type === 'note') {
    return (
      <div
        className={cn(
          'w-56 rounded-lg border border-yellow-500/30 bg-yellow-100/80 p-3 text-xs leading-relaxed whitespace-pre-wrap text-yellow-950 shadow-sm dark:bg-yellow-500/10 dark:text-yellow-100',
          selected && 'ring-2 ring-yellow-500/60',
        )}
      >
        {(node.data as { text: string }).text}
      </div>
    )
  }
  const s = summary({ ...node, type } as FlowNode)
  return (
    <div
      className={cn(
        'bg-card text-card-foreground w-60 rounded-xl border shadow-sm',
        selected && 'ring-ring ring-2',
        highlighted && 'ring-primary ring-4',
        issues.length > 0 && 'border-destructive/60',
        visited && !phase && 'border-emerald-500/50',
        trailed && !current && 'border-2 border-emerald-500',
        current &&
          'ring-primary border-primary shadow-primary/30 z-10 shadow-2xl ring-4 motion-safe:transition-shadow',
        phase && `ovas-phase ovas-phase-${phase}`,
      )}
      data-current={current || undefined}
      data-visited={trailed ? true : undefined}
    >
      {type !== 'start' && (
        <Handle type="target" position={Position.Left} className="!bg-muted-foreground !size-2.5 !border-0" />
      )}
      <div className="flex items-center gap-2 px-3 pt-3">
        <span className={cn('grid size-6 place-items-center rounded-md', k.tint)}>
          <Icon className="size-3.5" />
        </span>
        <span className="text-muted-foreground text-[10px] font-medium tracking-wide uppercase">
          {k.name}
        </span>
        {phase && <PhaseBadge phase={phase} tool={tool} />}
      </div>
      <div className="space-y-1.5 px-3 pt-1.5 pb-3">
        <div className="text-sm font-medium">{s.title}</div>
        {s.body && <div className="text-muted-foreground line-clamp-2 text-xs">{s.body}</div>}
        {type === 'tool_call' && (
          <ToolCallBody toolId={(node.data as { tool: { tool_id?: string } }).tool.tool_id} />
        )}
        <Chips items={s.chips} mono />
      </div>
      {issues.length > 0 && (
        <div className="border-destructive/30 bg-destructive/10 text-destructive flex items-start gap-1.5 rounded-b-xl border-t px-3 py-1.5 text-[11px]">
          <CircleAlert className="mt-px size-3 shrink-0" />
          <span>
            {issues[0].message}
            {issues.length > 1 ? ` (+${issues.length - 1})` : ''}
          </span>
        </div>
      )}
      {type !== 'end' && (
        <Handle
          type="source"
          position={Position.Right}
          className="!bg-muted-foreground !size-2.5 !border-0"
        />
      )}
    </div>
  )
})

/** "calls find_slots" on a Tool call node, from the workspace tools. */
function ToolCallBody({ toolId }: { toolId?: string }) {
  const { data: tools = [] } = useQuery(toolsQuery)
  const name = tools.find((t) => t.id === toolId)?.definition.name
  return (
    <div className="text-muted-foreground font-mono text-xs">
      {name ? `calls ${name}` : toolId ? 'tool deleted' : 'no tool chosen'}
    </div>
  )
}

export const ConditionEdge = memo(function ConditionEdge(props: EdgeProps<FlowEdge>) {
  const onStage = useContext(StageCanvas)
  const from = useInternalNode(props.source)
  const to = useInternalNode(props.target)
  // The stage is scaled with CSS, which skews where React Flow measures a handle; a step's own
  // size is not skewed, so an edge on the stage starts and ends where the handles are drawn.
  const ends =
    onStage && from?.measured.width && from.measured.height && to?.measured.height
      ? {
          sourceX: from.internals.positionAbsolute.x + from.measured.width,
          sourceY: from.internals.positionAbsolute.y + from.measured.height / 2,
          targetX: to.internals.positionAbsolute.x,
          targetY: to.internals.positionAbsolute.y + to.measured.height / 2,
        }
      : {}
  // On the stage an edge is one smooth curve from handle to handle, with no jogs where two steps
  // sit at slightly different heights; the builder keeps its stepped routing.
  const [path, mx, my] = onStage
    ? getBezierPath({ ...props, ...ends, curvature: 0.35 })
    : getSmoothStepPath({ ...props, borderRadius: 14 })
  const [x, y] = onStage
    ? clearOfSteps(path, ends.sourceX ?? props.sourceX, ends.targetX ?? props.targetX, mx, my)
    : [mx, my]
  const c = props.data?.condition
  const readOnly = useContext(ReadOnlyCanvas)
  const hasIssue = useBuilder((s) => !readOnly && !onStage && s.issues.some((i) => i.edge_id === props.id))
  const firing = useBuilder((s) =>
    !readOnly && s.activity.firing?.edgeId === props.id ? s.activity.firing.seq : 0,
  )
  const visitedInTest = useBuilder((s) => !readOnly && !onStage && s.activity.visitedEdges.includes(props.id))
  const takenOnStage = useCall(
    (s) => onStage && s.stage.ticker.some((t) => t.kind === 'branch' && t.edgeId === props.id),
  )
  const visited = visitedInTest || takenOnStage
  const trail = (firing || visited) && !hasIssue && !props.selected
  // The next way out of the active step, lit before the call takes it (the flow layout).
  const next = useCall((s) => onStage && !s.stage.ending && !takenOnStage && s.stage.node === props.source)
  return (
    <>
      <BaseEdge
        id={props.id}
        path={path}
        markerEnd={props.markerEnd}
        className={cn(firing && !onStage && 'ovas-edge-firing')}
        style={{
          stroke: hasIssue
            ? 'var(--destructive)'
            : props.selected
              ? 'var(--ring)'
              : trail
                ? 'var(--color-emerald-500)'
                : next
                  ? 'var(--color-violet-500)'
                  : 'var(--muted-foreground)',
          strokeOpacity: props.selected || hasIssue || firing || next ? 1 : visited ? 0.8 : 0.5,
          strokeWidth: onStage
            ? firing || visited || next
              ? 3.5
              : 1.5
            : firing
              ? 2.5
              : props.selected || visited
                ? 2
                : 1.25,
          strokeLinecap: 'round',
        }}
      />
      {next && <path d={path} className="ovas-edge-flow" aria-hidden />}
      {firing > 0 && <EdgePulse key={firing} path={path} />}
      {c && (
        <EdgeLabelRenderer>
          <div
            className={cn(
              'nodrag nopan bg-background pointer-events-auto absolute flex max-w-52 cursor-pointer items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] shadow-xs',
              // On the stage a label wraps instead of being cut off, and is kept clear of the nodes.
              onStage && 'max-w-48 rounded-xl py-1 text-xs',
              onStage && visited && 'border-emerald-500',
              onStage && next && 'border-violet-500 text-violet-600 dark:text-violet-300',
              props.selected && 'border-ring',
              hasIssue && 'border-destructive text-destructive',
            )}
            style={{ transform: `translate(-50%, -50%) translate(${x}px, ${y}px)` }}
            onClick={() => !readOnly && !onStage && useBuilder.getState().select({ edges: [props.id] })}
          >
            {props.data?.order ? (
              <span className="text-muted-foreground tabular-nums">{props.data.order}</span>
            ) : null}
            {c.kind === 'llm' && (
              <>
                <Sparkles className="size-3 shrink-0 text-violet-500" />
                <span className={onStage ? 'break-words' : 'truncate'}>{c.text}</span>
              </>
            )}
            {c.kind === 'cel' && (
              <span
                className={cn('font-mono text-sky-700 dark:text-sky-300', onStage ? 'break-all' : 'truncate')}
              >
                {c.expr || '…'}
              </span>
            )}
            {c.kind === 'else' && <span className="text-muted-foreground italic">else</span>}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  )
})

/**
 * Where an edge's label sits on the stage. Usually the middle of the curve; but an edge that runs
 * past a whole column of steps would put its middle on one of them, so its label goes in the clear
 * run just after the step it leaves (the layout leaves that run free).
 */
const COLUMN_PITCH = 440
function clearOfSteps(path: string, sx: number, tx: number, mx: number, my: number): [number, number] {
  if (Math.abs(tx - sx) < COLUMN_PITCH + 40 || typeof document === 'undefined') return [mx, my]
  const el = document.createElementNS('http://www.w3.org/2000/svg', 'path')
  el.setAttribute('d', path)
  if (typeof el.getTotalLength !== 'function') return [mx, my]
  const total = el.getTotalLength()
  const want = sx + (Math.sign(tx - sx) * (COLUMN_PITCH - 240)) / 2
  for (let i = 0; i <= 40; i++) {
    const p = el.getPointAtLength((total * i) / 40)
    if ((tx > sx && p.x >= want) || (tx < sx && p.x <= want)) return [p.x, p.y]
  }
  return [mx, my]
}

/** A dot that travels along a firing edge once; skipped with reduced motion (MVP FR-24). */
function EdgePulse({ path }: { path: string }) {
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
    return null
  return (
    <circle
      r={4}
      fill="var(--color-emerald-500)"
      style={{ filter: 'drop-shadow(0 0 4px var(--color-emerald-500))' }}
    >
      <animateMotion dur="0.9s" repeatCount="1" fill="freeze" path={path} />
    </circle>
  )
}

export const nodeTypes = Object.fromEntries(Object.keys(KINDS).map((k) => [k, FlowNodeView]))
export const edgeTypes = { condition: ConditionEdge }
