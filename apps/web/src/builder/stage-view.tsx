import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Background, BackgroundVariant, ReactFlow, ReactFlowProvider, useReactFlow } from '@xyflow/react'
import { Bot, BookOpen, Loader2, Maximize, Phone, Square, Wrench, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from 'cn'
import { useCall } from './call-store'
import { edgeTypes, nodeTypes, PHASE_LABEL, StageCanvas } from './flow-components'
import { useBuilder } from './store'
import type { SimulatedCallEnd } from '@/api/simulated-caller'
import { HOPS, type Hop, type StageMessage, type StageState, type TickerItem, type ToolCard } from './stage'
import { formatMs } from '@/lib/latency'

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

/**
 * The hops between the two voices (FR-7): each lights as the current line passes it. Lit hops
 * differ by colour, so reduced motion loses nothing; the transition only fades when motion is allowed.
 */
export function HopStrip({
  lit,
  ms = {},
}: {
  lit: Hop[]
  /** Milliseconds a hop took, from the turn's stored latency; a hop that was not timed stays blank. */
  ms?: Partial<Record<Hop, number | null>>
}) {
  return (
    <ol aria-label="Hops" className="flex flex-wrap items-start justify-center gap-x-1 gap-y-2 text-xs">
      {HOPS.map((h, i) => (
        <li key={h} className="flex items-start gap-1">
          {i > 0 && (
            <span aria-hidden className="text-muted-foreground pt-0.5">
              →
            </span>
          )}
          <span className="flex flex-col items-center gap-0.5">
            <span
              data-lit={lit.includes(h)}
              className={cn(
                'rounded-full border px-2 py-0.5 motion-safe:transition-colors',
                lit.includes(h)
                  ? 'bg-primary text-primary-foreground border-primary'
                  : 'text-muted-foreground',
              )}
            >
              {HOP_LABEL[h]}
            </span>
            <span data-testid={`hop-ms-${h}`} className="text-muted-foreground h-4 tabular-nums">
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
  const step = useBuilder((s) => stepName(s.nodes, nodeId ?? undefined))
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

/** Eases the view to the step the call just triggered, or fits the whole flow (FR-12). */
function Camera({ follow }: { follow: boolean }) {
  const rf = useReactFlow()
  const nodeId = useBuilder((s) => s.activity.nodeId)
  useEffect(() => {
    const duration = reducedMotion() ? 0 : 600
    const n = follow && nodeId ? rf.getNode(nodeId) : undefined
    if (!n) {
      void rf.fitView({ padding: 0.15, duration })
      return
    }
    const w = n.measured?.width ?? 240
    const h = n.measured?.height ?? 120
    void rf.setCenter(n.position.x + w / 2, n.position.y + h / 2, { zoom: 1, duration })
  }, [rf, follow, nodeId])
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

/** The flow layout (FR-12, FR-13): the call rolling on the left, the agent's live flow on the right. */
export function FlowLayout({ stage }: { stage: StageState }) {
  const nodes = useBuilder((s) => s.nodes)
  const edges = useBuilder((s) => s.edges)
  const setHighlight = useCall((s) => s.setHighlight)
  const [follow, setFollow] = useState(true)
  const list = useRef<HTMLOListElement>(null)
  // Nothing on the flow is selectable or draggable: the stage only observes (NFR-2).
  const shown = useMemo(() => nodes.map((n) => ({ ...n, selected: false })), [nodes])
  const shownEdges = useMemo(() => edges.map((e) => ({ ...e, selected: false })), [edges])
  useEffect(() => {
    const el = list.current
    if (el) el.scrollTop = el.scrollHeight
  }, [stage.messages.length])
  const last = stage.messages.length - 1
  return (
    <div className="flex h-full flex-col gap-3 px-6 pt-14 pb-4">
      <div className="flex min-h-0 flex-1 gap-4">
        <ol
          ref={list}
          aria-label="Conversation"
          className="flex w-[380px] shrink-0 flex-col gap-2 overflow-y-auto pr-1"
        >
          {stage.messages.map((m, i) => {
            const age = last - i
            const step = stepName(nodes, m.nodeId)
            return (
              <li
                key={m.id}
                tabIndex={0}
                data-side={m.side}
                data-kind={m.kind}
                data-step={m.nodeId}
                onMouseEnter={() => setHighlight(m.nodeId ?? null)}
                onMouseLeave={() => setHighlight(null)}
                onFocus={() => setHighlight(m.nodeId ?? null)}
                onBlur={() => setHighlight(null)}
                // Older lines fade, never below readable (FR-12).
                style={{ opacity: age < 3 ? 1 : age < 6 ? 0.7 : 0.45 }}
                className={cn(
                  'rounded-xl border px-3 py-1.5 text-sm',
                  m.side === 'caller' ? 'bg-secondary mr-8' : 'bg-primary/10 ml-8',
                )}
              >
                <p className="text-muted-foreground flex justify-between text-[10px] tracking-wide uppercase">
                  <span>{m.side === 'caller' ? 'Caller' : 'Agent'}</span>
                  {step && <span data-testid="line-step">{step}</span>}
                </p>
                {m.kind === 'tool' && m.tool ? (
                  <ToolBubble tool={m.tool} />
                ) : m.kind === 'knowledge' && m.knowledge ? (
                  <span>
                    Knowledge “{m.knowledge.query}”: {m.knowledge.results}{' '}
                    {m.knowledge.results === 1 ? 'result' : 'results'}
                  </span>
                ) : (
                  m.text
                )}
              </li>
            )
          })}
          {stage.ending && (
            <li role="status" className="text-muted-foreground self-center pt-2 text-sm">
              {endingLine(stage.ending, stage.outcome)}
            </li>
          )}
        </ol>
        <div className="relative min-w-0 flex-1 rounded-xl border" aria-label="Agent flow" role="group">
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
                fitView
                fitViewOptions={{ padding: 0.15 }}
                minZoom={0.2}
                proOptions={{ hideAttribution: true }}
              >
                <Background variant={BackgroundVariant.Dots} gap={18} size={1} />
                <Camera follow={follow} />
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
function Waveform({ active }: { active: boolean }) {
  return (
    <span aria-hidden data-testid="waveform" data-active={active} className="flex h-8 items-end gap-1.5">
      {active &&
        [0.55, 1, 0.7, 0.9, 0.45, 0.8, 0.6].map((h, i) => (
          <span
            key={i}
            className="bg-primary h-full w-1.5 origin-bottom rounded-full motion-safe:animate-[ovas-bar_0.9s_ease-in-out_infinite]"
            style={{ transform: `scaleY(${h})`, animationDelay: `${i * 0.11}s` }}
          />
        ))}
    </span>
  )
}

function Avatar({ icon, speaking, label }: { icon: React.ReactNode; speaking: boolean; label: string }) {
  // Speaking shows as a ring and a waveform; the ring only pulses when motion is allowed (FR-5).
  return (
    <div className="flex flex-col items-center gap-3">
      <div
        role="img"
        aria-label={speaking ? `${label} is speaking` : `${label} is quiet`}
        data-speaking={speaking}
        className={cn(
          'bg-muted text-muted-foreground flex size-36 items-center justify-center rounded-full ring-8 ring-transparent transition-shadow',
          speaking && 'ring-primary/70 text-foreground shadow-lg motion-safe:animate-pulse',
        )}
      >
        {icon}
      </div>
      <Waveform active={speaking} />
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
          {stage.messages.map((m, i) =>
            m.kind === 'knowledge' && m.knowledge ? (
              // Looked up, then out of the way once the agent has answered from it.
              <li
                key={m.id}
                data-side="agent"
                data-kind="knowledge"
                className={cn(
                  'text-muted-foreground flex items-center gap-2 self-end text-sm',
                  stage.messages.slice(i + 1).some((n) => n.kind === 'line' && n.side === 'agent') &&
                    'opacity-50',
                )}
              >
                <BookOpen className="size-4" aria-hidden />
                Knowledge “{m.knowledge.query}”: {m.knowledge.results}{' '}
                {m.knowledge.results === 1 ? 'result' : 'results'}
              </li>
            ) : m.kind === 'tool' && m.tool ? (
              <li
                key={m.id}
                data-side="agent"
                data-kind="tool"
                className="max-w-[80%] self-end rounded-2xl border border-amber-500/40 bg-amber-500/10 px-4 py-2"
              >
                <ToolBubble tool={m.tool} />
              </li>
            ) : (
              <li
                key={m.id}
                data-side={m.side}
                className={cn(
                  'max-w-[80%] rounded-2xl px-4 py-2 text-lg',
                  m.side === 'caller'
                    ? 'bg-secondary self-start'
                    : 'bg-primary text-primary-foreground self-end',
                )}
              >
                {m.text}
                {m.heardAs !== undefined && (
                  <p className="text-xs opacity-80">
                    Heard as: <span data-testid="heard-as">{m.heardAs}</span>
                  </p>
                )}
                {m.latency && <LatencyChips latency={m.latency} />}
              </li>
            ),
          )}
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
          <FlowLayout stage={stage} />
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
