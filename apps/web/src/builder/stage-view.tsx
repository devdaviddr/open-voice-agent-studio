import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import {
  Background,
  BackgroundVariant,
  ReactFlow,
  ReactFlowProvider,
  getViewportForBounds,
  useNodesInitialized,
  useReactFlow,
} from '@xyflow/react'
import { Bot, BookOpen, Loader2, Maximize, Phone, Square, Wrench, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from 'cn'
import { useCall } from './call-store'
import { edgeTypes, nodeTypes, PHASE_LABEL, StageCanvas } from './flow-components'
import { useBuilder } from './store'
import type { SimulatedCallEnd } from '@/api/simulated-caller'
import { HOPS, type Hop, type StageMessage, type StageState, type TickerItem, type ToolCard } from './stage'
import { formatMs } from '@/lib/latency'
import { spreadForStage } from './stage-layout'

const STAGE_W = 1280
const STAGE_H = 720

/** How the call ended, as one line (FR-4). */
export function endingLine(reason: SimulatedCallEnd, outcome?: string | null): string {
  switch (reason) {
    case 'script_done':
      return 'The caller hung up after its last line.'
    case 'turn_limit':
      return 'The caller hung up at the turn limit.'
    case 'stopped':
      return 'The builder stopped the call.'
    case 'agent_ended':
      return outcome ? `The agent ended the call (${outcome}).` : 'The agent ended the call.'
    default:
      return 'The call failed.'
  }
}

const HOP_LABEL: Record<Hop, string> = {
  caller_voice: 'Caller voice',
  call_audio: 'Call audio',
  whisper: 'Whisper',
  model: 'Model',
  kokoro: 'Kokoro',
  agent_voice: 'Agent voice',
}

/** The same hops, short enough for six equal columns. */
const HOP_SHORT: Record<Hop, string> = {
  caller_voice: 'Caller',
  call_audio: 'Audio',
  whisper: 'Whisper',
  model: 'Model',
  kokoro: 'Kokoro',
  agent_voice: 'Agent',
}

/**
 * The hops between the two voices (FR-7): each lights as the current line passes it. Lit hops
 * differ by colour, so reduced motion loses nothing; the transition only fades when motion is allowed.
 */
export function HopStrip({
  lit,
  ms = {},
  compact = false,
}: {
  lit: Hop[]
  /** Milliseconds a hop took, from the turn's stored latency; a hop that was not timed stays blank. */
  ms?: Partial<Record<Hop, number | null>>
  /** Six equal columns for the flow layout's narrow call column, each figure under its own pill. */
  compact?: boolean
}) {
  return (
    <ol
      aria-label="Hops"
      className={cn(
        compact
          ? 'grid grid-cols-6 gap-1 text-[11px]'
          : 'flex flex-wrap items-start justify-center gap-x-1 gap-y-2 text-xs',
      )}
    >
      {HOPS.map((h, i) => (
        <li key={h} className={cn('flex items-start gap-1', compact && 'min-w-0 justify-center')}>
          {i > 0 && !compact && (
            <span aria-hidden className="text-muted-foreground pt-0.5">
              →
            </span>
          )}
          <span className={cn('flex flex-col items-center gap-0.5', compact && 'w-full min-w-0')}>
            <span
              data-lit={lit.includes(h)}
              title={HOP_LABEL[h]}
              className={cn(
                'rounded-full border px-2 py-0.5 motion-safe:transition-colors',
                compact && 'w-full truncate px-1 text-center',
                lit.includes(h)
                  ? 'bg-primary text-primary-foreground border-primary'
                  : 'text-muted-foreground',
              )}
            >
              {compact ? HOP_SHORT[h] : HOP_LABEL[h]}
            </span>
            <span
              data-testid={`hop-ms-${h}`}
              className={cn(
                'text-muted-foreground h-4 tabular-nums',
                ms[h] != null && 'text-foreground font-medium',
              )}
            >
              {ms[h] == null ? '' : formatMs(ms[h])}
            </span>
          </span>
        </li>
      ))}
    </ol>
  )
}

/** An agent reply's turn latency by stage; a stage that was not timed has a blank figure (FR-7). */
function LatencyChips({ latency }: { latency: NonNullable<StageMessage['latency']> }) {
  const chips: [string, number | null][] = [
    ['Whisper', latency.stt],
    ['Model', latency.llm],
    ['Kokoro', latency.tts],
    ['First word', latency.e2e],
  ]
  return (
    <p aria-label="Turn latency" className="mt-1 flex flex-wrap gap-x-3 text-xs opacity-80">
      {chips.map(([name, ms]) => (
        <span key={name} data-stage={name}>
          {name} <span className="tabular-nums">{ms === null ? '' : formatMs(ms)}</span>
        </span>
      ))}
    </p>
  )
}

/** A workspace tool call: what was sent, then status and latency, as the console's tool row (FR-10). */
function ToolBubble({ tool }: { tool: ToolCard }) {
  const args = Object.entries(tool.args)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(', ')
  const done = tool.status !== undefined
  return (
    <div className="flex flex-col gap-1 font-mono text-sm">
      <span className="flex flex-wrap items-center gap-2">
        <Wrench className="size-4" aria-hidden />
        <span className="font-medium">{tool.name}</span>
        <span className="opacity-80">({args})</span>
        {tool.mock && <span className="rounded border px-1 text-xs">mock</span>}
        <span className="ml-auto" data-testid="tool-state">
          {done ? (
            `${String(tool.status)} · ${tool.latencyMs} ms`
          ) : (
            <Loader2 className="size-4 motion-safe:animate-spin" aria-label="Calling" />
          )}
        </span>
      </span>
      {tool.error && <span className="text-destructive">{tool.error}</span>}
    </div>
  )
}

/** The agent's card: its step, what it is doing, and what it has collected so far (FR-9). */
function AgentCard({ details }: { details: StageState['details'] }) {
  // The same activity the canvas's active-node badge shows, so the two always agree.
  const { nodeId, phase, tool } = useBuilder((s) => s.activity)
  // After the call ends the badge's activity clears; the stage still knows the last step.
  const lastNode = useCall((s) => s.stage.node)
  const step = useBuilder((s) => stepName(s.nodes, nodeId ?? lastNode ?? undefined))
  const doing = phase === 'tool' && tool ? `calling ${tool}` : phase ? PHASE_LABEL[phase] : null
  return (
    <div className="flex w-full flex-col gap-2 text-sm">
      <p>
        Step: <span data-testid="agent-step">{step ?? '—'}</span>
      </p>
      <p className="text-muted-foreground" data-testid="agent-phase">
        {doing ?? ''}
      </p>
      {details.length > 0 && (
        <dl aria-label="Collected details" className="bg-muted/50 rounded-lg p-2 text-left">
          {details.map((d) => (
            <div key={d.name} className="flex justify-between gap-2">
              <dt className="text-muted-foreground">{d.name}</dt>
              <dd className="font-medium">
                {typeof d.value === 'string' ? d.value : JSON.stringify(d.value)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  )
}

const reducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false

/** A step's name on the canvas, for tagging lines with it. */
function stepName(nodes: { id: string; type?: string; data: unknown }[], id: string | undefined) {
  if (!id) return null
  const n = nodes.find((x) => x.id === id)
  if (!n) return null
  const d = n.data as { label?: string }
  return d.label ?? n.type ?? id
}

/**
 * One message of the call, the same in both layouts: a caller's or agent's line with what Whisper
 * heard and the turn's latency, a workspace tool call, or a knowledge lookup (FR-6–FR-10).
 */
function MessageItem({
  m,
  answered,
  compact = false,
  step,
  liProps,
}: {
  m: StageMessage
  /** A knowledge lookup the agent has since answered from, shown quieter. */
  answered: boolean
  compact?: boolean
  /** The step that said or heard this line, tagged on it in the flow layout (FR-13). */
  step?: string | null
  liProps?: React.HTMLAttributes<HTMLLIElement> & { 'data-step'?: string }
}) {
  const tag = step ? (
    <span data-testid="line-step" className="text-muted-foreground text-[10px] tracking-wide uppercase">
      {step}
    </span>
  ) : null
  if (m.kind === 'knowledge' && m.knowledge)
    return (
      <li
        {...liProps}
        data-side="agent"
        data-kind="knowledge"
        className={cn(
          'text-muted-foreground flex items-center gap-2 self-end text-sm',
          answered && 'opacity-50',
        )}
      >
        <BookOpen className="size-4" aria-hidden />
        Knowledge “{m.knowledge.query}”: {m.knowledge.results}{' '}
        {m.knowledge.results === 1 ? 'result' : 'results'}
        {tag}
      </li>
    )
  if (m.kind === 'tool' && m.tool)
    return (
      <li
        {...liProps}
        data-side="agent"
        data-kind="tool"
        className="max-w-[85%] self-end rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-2"
      >
        <ToolBubble tool={m.tool} />
        {tag}
      </li>
    )
  return (
    <li
      {...liProps}
      data-side={m.side}
      data-kind="line"
      className={cn(
        'rounded-2xl',
        compact ? 'max-w-[88%] px-3 py-1.5 text-sm' : 'max-w-[80%] px-4 py-2 text-lg',
        m.side === 'caller' ? 'bg-secondary self-start' : 'bg-primary text-primary-foreground self-end',
      )}
    >
      {m.text}
      {m.heardAs !== undefined && (
        <p className="text-xs opacity-80">
          Heard as: <span data-testid="heard-as">{m.heardAs}</span>
        </p>
      )}
      {m.latency && <LatencyChips latency={m.latency} />}
      {tag && <p className="opacity-80">{tag}</p>}
    </li>
  )
}

/** Slow in, slow out, so a move between two steps reads as one glide (FR-12). */
const easeInOut = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2)

/** The smallest zoom at which a step's text still reads on the stage. */
const READABLE_ZOOM = 0.75

/**
 * Glides the view to the step the call is in, framed with the steps it can go to next while the
 * text stays readable (never below READABLE_ZOOM, so a far step is left out rather than shrinking
 * everything). Before the first step, or with following off, the whole flow is framed (FR-12,
 * FR-18). Reduced motion jumps instead of gliding.
 */
function Camera({ follow, width, height }: { follow: boolean; width: number; height: number }) {
  const rf = useReactFlow()
  const ready = useNodesInitialized()
  // The step the call is in stays framed after the call ends, rather than zooming out to all of it.
  const nodeId = useCall((s) => s.stage.node)
  useEffect(() => {
    if (!ready || !width || !height) return
    const duration = reducedMotion() ? 0 : 1100
    const motion = { duration, ease: easeInOut, interpolate: 'smooth' as const }
    const active = follow && nodeId ? rf.getNode(nodeId) : undefined
    if (!active) {
      void rf.fitView({ padding: 0.12, ...motion })
      return
    }
    // Start with the active step, and add where it leads while the frame stays readable.
    const ahead = rf
      .getEdges()
      .filter((e) => e.source === active.id)
      .map((e) => rf.getNode(e.target))
      .filter((n) => n !== undefined)
    let framed = [active]
    let view = getViewportForBounds(rf.getNodesBounds(framed), width, height, 0.2, 1.1, 0.12)
    for (const n of ahead) {
      const next = getViewportForBounds(rf.getNodesBounds([...framed, n]), width, height, 0.2, 1.1, 0.12)
      if (next.zoom < READABLE_ZOOM) continue
      framed = [...framed, n]
      view = next
    }
    void rf.setViewport(view, motion)
  }, [rf, ready, width, height, follow, nodeId])
  return null
}

/** The latest reply's stage timings, as milliseconds per hop (FR-7). */
function hopMs(stage: StageState): Partial<Record<Hop, number | null>> {
  const latest = stage.messages.findLast((m) => m.latency)?.latency
  return latest ? { whisper: latest.stt, model: latest.llm, kokoro: latest.tts } : {}
}

/** One ticker item as a short line. */
export function tickerText(item: TickerItem, step: (id: string) => string): string {
  switch (item.kind) {
    case 'step':
      return `→ ${step(item.nodeId)}`
    case 'branch':
      return `branch: ${item.condition}`
    case 'detail':
      return `${item.name} = ${typeof item.value === 'string' ? item.value : JSON.stringify(item.value)}`
    case 'tool':
      return `${item.name} ${String(item.status)} · ${item.latencyMs} ms`
  }
}

/**
 * Under the flow (FR-14): each step entered, branch taken, detail collected and tool result, in the
 * order they fired, the strip scrolled to the newest. Items slide in only when motion is allowed.
 */
export function StepTicker({
  items,
  nodes,
}: {
  items: TickerItem[]
  nodes: { id: string; type?: string; data: unknown }[]
}) {
  const strip = useRef<HTMLOListElement>(null)
  useEffect(() => {
    const el = strip.current
    if (el) el.scrollLeft = el.scrollWidth
  }, [items.length])
  return (
    <ol
      ref={strip}
      aria-label="Step ticker"
      className="flex h-11 shrink-0 items-center gap-2 overflow-x-auto"
    >
      {items.map((item, i) => (
        <li
          key={item.id}
          data-kind={item.kind}
          aria-current={i === items.length - 1 ? 'true' : undefined}
          className={cn(
            'shrink-0 rounded-full border px-3 py-1 text-xs whitespace-nowrap',
            'motion-safe:animate-in motion-safe:fade-in motion-safe:slide-in-from-right-4',
            i === items.length - 1 && 'bg-primary text-primary-foreground border-primary',
          )}
        >
          {tickerText(item, (id) => stepName(nodes, id) ?? id)}
        </li>
      ))}
    </ol>
  )
}

/** The flow panel's size in pixels, kept current, so the camera frames steps for the room it has. */
function usePanelSize() {
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const read = () => setSize({ width: el.clientWidth, height: el.clientHeight })
    read()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(read)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return [ref, size] as const
}

/** One speaker's card: avatar with its ring and waveform, the full name, and a clear speaking state. */
function SpeakerCard({
  title,
  sub,
  speaking,
  icon,
}: {
  title: string
  sub: string
  speaking: boolean
  icon: React.ReactNode
}) {
  return (
    <div
      data-speaking={speaking}
      className={cn(
        'flex min-w-0 flex-1 flex-col gap-2 rounded-xl border p-3 motion-safe:transition-colors',
        speaking ? 'border-primary bg-primary/5' : 'bg-card',
      )}
    >
      <div className="flex items-center gap-3">
        <Avatar compact icon={icon} speaking={speaking} label={title} />
        <div className="min-w-0 flex-1 text-left">
          <p className="line-clamp-3 text-sm leading-tight font-semibold break-words" title={title}>
            {title}
          </p>
          <p className="text-muted-foreground truncate text-xs">{sub}</p>
        </div>
      </div>
      <p
        aria-live="polite"
        className={cn(
          'flex items-center gap-1.5 self-start rounded-full px-2 py-0.5 text-xs font-medium',
          speaking ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground',
        )}
      >
        <span
          aria-hidden
          className={cn(
            'size-1.5 rounded-full',
            speaking ? 'bg-primary-foreground motion-safe:animate-pulse' : 'bg-muted-foreground/60',
          )}
        />
        {speaking ? 'Speaking' : 'Listening'}
      </p>
    </div>
  )
}

/** Both speakers, with the same ring and waveform as side by side (FR-5, FR-17). */
function SpeakerStrip({ stage, agentName }: { stage: StageState; agentName: string }) {
  const { caller } = stage
  if (!caller) return null
  return (
    <div className="flex items-stretch gap-3">
      <SpeakerCard
        title={caller.name}
        sub={`Turn ${stage.turn} of ${caller.total}`}
        speaking={stage.speaking.caller}
        icon={<Phone className="size-5" />}
      />
      <SpeakerCard
        title={agentName}
        sub="Voice agent"
        speaking={stage.speaking.agent}
        icon={<Bot className="size-5" />}
      />
    </div>
  )
}

/** The flow layout (FR-12, FR-13): the call rolling on the left, the agent's live flow on the right. */
export function FlowLayout({ stage, agentName = 'Agent' }: { stage: StageState; agentName?: string }) {
  const nodes = useBuilder((s) => s.nodes)
  const edges = useBuilder((s) => s.edges)
  const setHighlight = useCall((s) => s.setHighlight)
  const [follow, setFollow] = useState(true)
  const list = useRef<HTMLOListElement>(null)
  const [panel, size] = usePanelSize()
  // Nothing on the flow is selectable or draggable: the stage only observes (NFR-2). It shows the
  // steps spread out and without sticky notes, so labels stay clear of them.
  const shown = useMemo(() => spreadForStage(nodes).map((n) => ({ ...n, selected: false })), [nodes])
  const shownEdges = useMemo(() => edges.map((e) => ({ ...e, selected: false })), [edges])
  const lastText = stage.messages.at(-1)?.text
  useEffect(() => {
    const el = list.current
    if (el) el.scrollTop = el.scrollHeight
  }, [stage.messages.length, lastText])
  const last = stage.messages.length - 1
  return (
    <div className="flex h-full flex-col gap-3 px-6 pt-14 pb-4">
      <div className="flex min-h-0 flex-1 gap-4">
        <div className="flex w-[400px] shrink-0 flex-col gap-3">
          <SpeakerStrip stage={stage} agentName={agentName} />
          <HopStrip compact lit={stage.hops} ms={hopMs(stage)} />
          <ol
            ref={list}
            aria-label="Conversation"
            className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto pr-1"
          >
            {stage.messages.map((m, i) => {
              const age = last - i
              return (
                <MessageItem
                  key={m.id}
                  m={m}
                  compact
                  answered={stage.messages.slice(i + 1).some((n) => n.kind === 'line' && n.side === 'agent')}
                  step={stepName(nodes, m.nodeId)}
                  liProps={{
                    tabIndex: 0,
                    'data-step': m.nodeId,
                    onMouseEnter: () => setHighlight(m.nodeId ?? null),
                    onMouseLeave: () => setHighlight(null),
                    onFocus: () => setHighlight(m.nodeId ?? null),
                    onBlur: () => setHighlight(null),
                    // Older lines fade, never below readable (FR-12).
                    style: { opacity: age < 3 ? 1 : age < 6 ? 0.7 : 0.45 },
                  }}
                />
              )
            })}
            {stage.ending && (
              <li role="status" className="text-muted-foreground self-center pt-2 text-sm">
                {endingLine(stage.ending, stage.outcome)}
              </li>
            )}
          </ol>
        </div>
        <div
          ref={panel}
          className="relative min-w-0 flex-1 rounded-xl border"
          aria-label="Agent flow"
          role="group"
        >
          <StageCanvas.Provider value>
            <ReactFlowProvider>
              <ReactFlow
                nodes={shown}
                edges={shownEdges}
                nodeTypes={nodeTypes}
                edgeTypes={edgeTypes}
                nodesDraggable={false}
                nodesConnectable={false}
                elementsSelectable={false}
                panOnDrag={false}
                zoomOnScroll={false}
                zoomOnPinch={false}
                zoomOnDoubleClick={false}
                minZoom={0.2}
                proOptions={{ hideAttribution: true }}
              >
                <Background variant={BackgroundVariant.Dots} gap={18} size={1} />
                <Camera follow={follow} width={size.width} height={size.height} />
              </ReactFlow>
            </ReactFlowProvider>
          </StageCanvas.Provider>
          <Button
            size="sm"
            variant={follow ? 'default' : 'outline'}
            aria-pressed={follow}
            className="absolute bottom-3 left-3 z-10"
            onClick={() => setFollow((f) => !f)}
          >
            Follow the active step
          </Button>
        </div>
      </div>
      <StepTicker items={stage.ticker} nodes={nodes} />
    </div>
  )
}

/** One 16:9 canvas scaled to fit the window, so a recording frames the same at any size (FR-1). */
function useFitScale() {
  const [scale, setScale] = useState(() =>
    Math.min(window.innerWidth / STAGE_W, window.innerHeight / STAGE_H),
  )
  useEffect(() => {
    const fit = () => setScale(Math.min(window.innerWidth / STAGE_W, window.innerHeight / STAGE_H))
    window.addEventListener('resize', fit)
    return () => window.removeEventListener('resize', fit)
  }, [])
  return scale
}

/** Bars that move while a side speaks. Reduced motion keeps them still, at fixed heights (FR-5). */
function Waveform({ active, compact = false }: { active: boolean; compact?: boolean }) {
  return (
    <span
      aria-hidden
      data-testid="waveform"
      data-active={active}
      className={cn('flex items-end', compact ? 'h-5 gap-1' : 'h-8 gap-1.5')}
    >
      {active &&
        [0.55, 1, 0.7, 0.9, 0.45, 0.8, 0.6].map((h, i) => (
          <span
            key={i}
            className={cn(
              'bg-primary h-full origin-bottom rounded-full motion-safe:animate-[ovas-bar_0.9s_ease-in-out_infinite]',
              compact ? 'w-1' : 'w-1.5',
            )}
            style={{ transform: `scaleY(${h})`, animationDelay: `${i * 0.11}s` }}
          />
        ))}
    </span>
  )
}

function Avatar({
  icon,
  speaking,
  label,
  compact = false,
}: {
  icon: React.ReactNode
  speaking: boolean
  label: string
  compact?: boolean
}) {
  // Speaking shows as a ring and a waveform; the ring only pulses when motion is allowed (FR-5).
  return (
    <div className={cn('flex flex-col items-center', compact ? 'gap-1' : 'gap-3')}>
      <div
        role="img"
        aria-label={speaking ? `${label} is speaking` : `${label} is quiet`}
        data-speaking={speaking}
        className={cn(
          'bg-muted text-muted-foreground flex items-center justify-center rounded-full ring-transparent transition-shadow',
          compact ? 'size-11 ring-4' : 'size-36 ring-8',
          speaking && 'ring-primary/70 text-foreground shadow-lg motion-safe:animate-pulse',
        )}
      >
        {icon}
      </div>
      <Waveform active={speaking} compact={compact} />
    </div>
  )
}

function Side({
  title,
  role,
  voice,
  speaking,
  icon,
  children,
}: {
  title: string
  role: string
  voice: string
  speaking: boolean
  icon: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <section aria-label={title} className="flex w-72 shrink-0 flex-col items-center gap-3 text-center">
      <Avatar icon={icon} speaking={speaking} label={title} />
      <h2 className="text-2xl font-semibold">{title}</h2>
      <p className="text-muted-foreground text-sm">{role}</p>
      <p className="text-muted-foreground text-sm">Voice: {voice}</p>
      {children}
    </section>
  )
}

/** The side-by-side layout (FR-6): caller left, agent right, the conversation between them. */
export function SideBySide({
  stage,
  agentName,
  agentVoice,
}: {
  stage: StageState
  agentName: string
  agentVoice: string
}) {
  const { caller } = stage
  const list = useRef<HTMLOListElement>(null)
  useEffect(() => {
    const el = list.current
    if (el) el.scrollTop = el.scrollHeight
  }, [stage.messages.length])
  if (!caller) return null
  return (
    <div className="flex h-full items-center justify-between gap-8 px-10">
      <Side
        title={caller.name}
        role={caller.kind === 'persona' ? 'Simulated caller · AI persona' : 'Simulated caller · scripted'}
        voice={caller.voice}
        speaking={stage.speaking.caller}
        icon={<Phone className="size-12" />}
      >
        <p className="text-sm">
          {caller.kind === 'persona' ? 'Goal: ' : 'Opens with: '}
          {caller.goal}
        </p>
        <p className="text-muted-foreground text-sm tabular-nums">
          Turn {stage.turn} of {caller.total}
        </p>
      </Side>
      <div className="flex min-w-0 flex-1 flex-col gap-4">
        <HopStrip lit={stage.hops} ms={hopMs(stage)} />
        <ol
          ref={list}
          aria-label="Conversation"
          className="flex h-[520px] min-w-0 flex-1 flex-col gap-3 overflow-y-auto px-2"
        >
          {stage.messages.map((m, i) => (
            <MessageItem
              key={m.id}
              m={m}
              answered={stage.messages.slice(i + 1).some((n) => n.kind === 'line' && n.side === 'agent')}
            />
          ))}
          {stage.ending && (
            <li role="status" className="text-muted-foreground self-center pt-2 text-sm">
              {endingLine(stage.ending, stage.outcome)}
            </li>
          )}
        </ol>
      </div>
      <Side
        title={agentName}
        role="Voice agent"
        voice={agentVoice}
        speaking={stage.speaking.agent}
        icon={<Bot className="size-12" />}
      >
        <AgentCard details={stage.details} />
      </Side>
    </div>
  )
}

/**
 * The demo stage (FR-1–FR-6): an overlay over the builder, never a route, so the call keeps running
 * underneath. Esc closes it, F toggles full screen, Stop ends the call.
 */
export function DemoStage({ agentName, agentVoice }: { agentName: string; agentVoice: string }) {
  const open = useCall((s) => s.stageOpen)
  const stage = useCall((s) => s.stage)
  const stopCall = useCall((s) => s.stopCall)
  const layout = useCall((s) => s.layout)
  const setLayout = useCall((s) => s.setLayout)
  const close = useCall((s) => s.closeStage)
  const scale = useFitScale()
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === 'Escape') close()
      else if (e.key === 'f' || e.key === 'F') toggleFullScreen(root.current)
      else if (e.key === '1') setLayout('side')
      else if (e.key === '2') setLayout('flow')
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, close, setLayout])

  if (!open || !stage.caller) return null
  const running = stage.status === 'connecting' || stage.status === 'live'
  return createPortal(
    <div
      ref={root}
      role="region"
      aria-label="Demo stage"
      className="bg-background fixed inset-0 z-50 flex items-center justify-center overflow-hidden"
    >
      <div
        className="relative shrink-0"
        style={{ width: STAGE_W, height: STAGE_H, transform: `scale(${scale})` }}
      >
        {layout === 'flow' ? (
          <FlowLayout stage={stage} agentName={agentName} />
        ) : (
          <SideBySide stage={stage} agentName={agentName} agentVoice={agentVoice} />
        )}
        <div className="absolute top-3 right-3 z-10 flex gap-2">
          <Button
            size="sm"
            variant={layout === 'side' ? 'default' : 'outline'}
            aria-pressed={layout === 'side'}
            aria-label="Side by side (1)"
            onClick={() => setLayout('side')}
          >
            Side by side
          </Button>
          <Button
            size="sm"
            variant={layout === 'flow' ? 'default' : 'outline'}
            aria-pressed={layout === 'flow'}
            aria-label="Flow (2)"
            onClick={() => setLayout('flow')}
          >
            Flow
          </Button>
          {running && (
            <Button size="sm" variant="destructive" aria-label="Stop the call" onClick={() => stopCall?.()}>
              <Square className="size-3.5 fill-current" /> Stop
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            aria-label="Full screen (F)"
            onClick={() => toggleFullScreen(root.current)}
          >
            <Maximize className="size-3.5" />
          </Button>
          <Button size="sm" variant="outline" aria-label="Close the stage (Esc)" onClick={close}>
            <X className="size-3.5" />
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  )
}

function toggleFullScreen(el: HTMLElement | null) {
  // Browsers may refuse; the stage works without full screen (plan §4).
  if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => {})
  else void el?.requestFullscreen?.().catch(() => {})
}
