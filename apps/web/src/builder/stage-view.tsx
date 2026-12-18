import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Bot, BookOpen, Loader2, Maximize, Phone, Square, Wrench, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from 'cn'
import { useCall } from './call-store'
import { PHASE_LABEL } from './flow-components'
import { useBuilder } from './store'
import type { SimulatedCallEnd } from '@/api/simulated-caller'
import { HOPS, type Hop, type StageMessage, type StageState, type ToolCard } from './stage'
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
export function HopStrip({ lit }: { lit: Hop[] }) {
  return (
    <ol aria-label="Hops" className="flex items-center justify-center gap-1 text-xs">
      {HOPS.map((h, i) => (
        <li key={h} className="flex items-center gap-1">
          {i > 0 && (
            <span aria-hidden className="text-muted-foreground">
              →
            </span>
          )}
          <span
            data-lit={lit.includes(h)}
            className={cn(
              'rounded-full border px-2 py-0.5 motion-safe:transition-colors',
              lit.includes(h) ? 'bg-primary text-primary-foreground border-primary' : 'text-muted-foreground',
            )}
          >
            {HOP_LABEL[h]}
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
  const step = useBuilder((s) => {
    const n = s.nodes.find((x) => x.id === nodeId)
    return n && 'label' in n.data ? (n.data as { label: string }).label : (n?.type ?? null)
  })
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

function Avatar({ icon, speaking, label }: { icon: React.ReactNode; speaking: boolean; label: string }) {
  // Speaking shows as a ring, and pulses only when motion is allowed (FR-5).
  return (
    <div
      role="img"
      aria-label={speaking ? `${label} is speaking` : `${label} is quiet`}
      data-speaking={speaking}
      className={cn(
        'bg-muted text-muted-foreground flex size-28 items-center justify-center rounded-full ring-4 ring-transparent transition-shadow',
        speaking && 'ring-primary text-foreground motion-safe:animate-pulse',
      )}
    >
      {icon}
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
    <section aria-label={title} className="flex w-72 flex-col items-center gap-3 text-center">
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
        <HopStrip lit={stage.hops} />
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
  const close = useCall((s) => s.closeStage)
  const scale = useFitScale()
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === 'Escape') close()
      else if (e.key === 'f' || e.key === 'F') toggleFullScreen(root.current)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, close])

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
        <SideBySide stage={stage} agentName={agentName} agentVoice={agentVoice} />
        <div className="absolute top-3 right-3 flex gap-2">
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
