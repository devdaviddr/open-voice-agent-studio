// PROTOTYPE, throwaway (live-chat, Pocock `prototype` UI branch). Lives only on the
// `prototype/live-chat` branch; never merge it.
// Question: what should the chat view of a published agent look like?
// Plan: three structurally different variants on `/agents/$agentId/chat-prototype`, switched with
// `?variant=A|B|C` and the floating bar. A scripted vet-clinic call plays fixed session events
// (the same kinds the runtime stores) so the orb and the right-hand panel react without a model.
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  CalendarDays,
  CheckCircle2,
  ClipboardList,
  Mic,
  Pause,
  Play,
  Send,
  SkipForward,
  Stethoscope,
} from 'lucide-react'
import { cn } from 'cn'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

type Phase = 'idle' | 'listening' | 'thinking' | 'speaking'

type Ev =
  | { kind: 'user'; text: string }
  | { kind: 'agent'; text: string }
  | { kind: 'phase'; phase: Phase }
  | { kind: 'step'; label: string }
  | { kind: 'detail'; name: string; value: string }
  | { kind: 'tool'; name: string; status: 'running' | 'done'; result?: string[] }
  | { kind: 'ui'; card: 'slots' | 'summary' | 'advice'; title: string; items: string[] }

const SCRIPT: Ev[] = [
  { kind: 'step', label: 'Greeting' },
  { kind: 'phase', phase: 'speaking' },
  { kind: 'agent', text: 'Hi, you have reached Riverside Vets after hours. How can I help?' },
  { kind: 'phase', phase: 'listening' },
  { kind: 'user', text: 'Hi, my dog Max has been limping since this morning. Can we book a visit?' },
  { kind: 'phase', phase: 'thinking' },
  { kind: 'detail', name: 'pet.name', value: 'Max' },
  { kind: 'detail', name: 'pet.species', value: 'Dog' },
  { kind: 'detail', name: 'call_type', value: 'booking' },
  { kind: 'step', label: 'Book a visit' },
  { kind: 'phase', phase: 'speaking' },
  { kind: 'agent', text: 'Sorry to hear that. Is he putting weight on the leg, and which day suits you?' },
  { kind: 'phase', phase: 'listening' },
  { kind: 'user', text: 'Yes he is, just favouring it. Tomorrow if possible.' },
  { kind: 'phase', phase: 'thinking' },
  { kind: 'detail', name: 'urgency', value: 'routine' },
  { kind: 'tool', name: 'calcom_find_slots', status: 'running' },
  { kind: 'tool', name: 'calcom_find_slots', status: 'done', result: ['9:30 am', '11:00 am', '2:15 pm'] },
  {
    kind: 'ui',
    card: 'slots',
    title: 'Tomorrow at Riverside Vets',
    items: ['9:30 am', '11:00 am', '2:15 pm'],
  },
  { kind: 'phase', phase: 'speaking' },
  { kind: 'agent', text: 'Tomorrow I have 9:30, 11 or 2:15. Which works?' },
  { kind: 'phase', phase: 'listening' },
  { kind: 'user', text: '11 please. My email is sam@example.com.' },
  { kind: 'phase', phase: 'thinking' },
  { kind: 'detail', name: 'caller.email', value: 'sam@example.com' },
  { kind: 'tool', name: 'calcom_book', status: 'running' },
  { kind: 'tool', name: 'calcom_book', status: 'done', result: ['Booked 11:00 am', 'Confirmation sent'] },
  {
    kind: 'ui',
    card: 'summary',
    title: 'Visit booked',
    items: ['Max (dog), limping', 'Tomorrow 11:00 am', 'sam@example.com'],
  },
  { kind: 'step', label: 'Wrap up' },
  { kind: 'phase', phase: 'speaking' },
  { kind: 'agent', text: "You're booked for 11 tomorrow. Keep Max resting until then. Anything else?" },
  {
    kind: 'ui',
    card: 'advice',
    title: 'Until the visit',
    items: ['Keep walks short and on lead', 'No running or stairs', 'Call back if he stops using the leg'],
  },
  { kind: 'phase', phase: 'idle' },
]

type View = {
  phase: Phase
  step: string
  lines: { who: 'you' | 'agent'; text: string }[]
  details: { name: string; value: string }[]
  tools: { name: string; status: 'running' | 'done'; result?: string[] }[]
  cards: { card: 'slots' | 'summary' | 'advice'; title: string; items: string[] }[]
}

const EMPTY: View = { phase: 'idle', step: '', lines: [], details: [], tools: [], cards: [] }

/** The seam the real feature would test: session events in, view state out. */
function next(v: View, e: Ev): View {
  switch (e.kind) {
    case 'user':
      return { ...v, lines: [...v.lines, { who: 'you', text: e.text }] }
    case 'agent':
      return { ...v, lines: [...v.lines, { who: 'agent', text: e.text }] }
    case 'phase':
      return { ...v, phase: e.phase }
    case 'step':
      return { ...v, step: e.label }
    case 'detail':
      return {
        ...v,
        details: [...v.details.filter((d) => d.name !== e.name), { name: e.name, value: e.value }],
      }
    case 'tool': {
      const rest = v.tools.filter((t) => t.name !== e.name)
      return { ...v, tools: [...rest, { name: e.name, status: e.status, result: e.result }] }
    }
    case 'ui':
      return { ...v, cards: [...v.cards, { card: e.card, title: e.title, items: e.items }] }
  }
}

function usePlayback() {
  const [at, setAt] = useState(0)
  const [playing, setPlaying] = useState(true)
  useEffect(() => {
    if (!playing || at >= SCRIPT.length) return
    const e = SCRIPT[at]
    const wait = e.kind === 'agent' || e.kind === 'user' ? 1800 : 500
    const t = window.setTimeout(() => setAt((n) => n + 1), wait)
    return () => window.clearTimeout(t)
  }, [at, playing])
  const view = useMemo(() => SCRIPT.slice(0, at).reduce(next, EMPTY), [at])
  return {
    view,
    at,
    playing,
    setPlaying,
    step: () => setAt((n) => Math.min(n + 1, SCRIPT.length)),
    reset: () => setAt(0),
  }
}

/** A fake audio level: the real one would come from an AnalyserNode on each leg. */
function useLevel(phase: Phase) {
  const [level, setLevel] = useState(0)
  const raf = useRef(0)
  useEffect(() => {
    const tick = (t: number) => {
      const target =
        phase === 'speaking'
          ? 0.5 + 0.5 * Math.abs(Math.sin(t / 90) * Math.sin(t / 233))
          : phase === 'listening'
            ? 0.15 + 0.1 * Math.sin(t / 400)
            : phase === 'thinking'
              ? 0.1
              : 0.03
      setLevel((l) => l + (target - l) * 0.25)
      raf.current = requestAnimationFrame(tick)
    }
    raf.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf.current)
  }, [phase])
  return level
}

const PHASE_LABEL: Record<Phase, string> = {
  idle: 'Ready',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
}

const ORB_HUE: Record<Phase, string> = {
  idle: 'from-slate-300 via-slate-400 to-slate-500 dark:from-slate-600 dark:to-slate-800',
  listening: 'from-sky-300 via-sky-500 to-indigo-500',
  thinking: 'from-violet-300 via-violet-500 to-fuchsia-500',
  speaking: 'from-fuchsia-400 via-violet-500 to-indigo-600',
}

function Orb({ phase, size = 220 }: { phase: Phase; size?: number }) {
  const level = useLevel(phase)
  const scale = 1 + level * 0.25
  return (
    <div
      className="relative flex items-center justify-center"
      style={{ width: size, height: size }}
      role="img"
      aria-label={`Agent is ${PHASE_LABEL[phase].toLowerCase()}`}
    >
      <div
        className={cn(
          'absolute inset-0 rounded-full bg-violet-500/25 blur-2xl transition-opacity dark:bg-violet-400/25',
          phase === 'idle' ? 'opacity-30' : 'opacity-100',
        )}
        style={{ transform: `scale(${1 + level * 0.6})` }}
      />
      <div
        className={cn(
          'relative rounded-full bg-gradient-to-br shadow-2xl transition-colors duration-700',
          ORB_HUE[phase],
          phase === 'thinking' && 'motion-safe:animate-spin [animation-duration:3s]',
        )}
        style={{ width: size * 0.62, height: size * 0.62, transform: `scale(${scale})` }}
      >
        <div className="bg-background/30 absolute top-[18%] left-[22%] size-1/4 rounded-full blur-md" />
      </div>
    </div>
  )
}

function Lines({ lines, compact }: { lines: View['lines']; compact?: boolean }) {
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => {
    void end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' })
  }, [lines.length])
  return (
    <div className="flex flex-col gap-2">
      {lines.map((l, i) => (
        <p
          key={i}
          className={cn(
            'max-w-[85%] rounded-2xl px-4 py-2 motion-safe:animate-in motion-safe:fade-in motion-safe:slide-in-from-bottom-2',
            compact ? 'text-sm' : 'text-base',
            l.who === 'you' ? 'bg-secondary self-end' : 'bg-primary text-primary-foreground self-start',
          )}
        >
          {l.text}
        </p>
      ))}
      <div ref={end} />
    </div>
  )
}

function Composer() {
  return (
    <div className="flex items-center gap-2 border-t p-3">
      <Button size="icon" variant="default" aria-label="Hold to talk">
        <Mic className="size-4" />
      </Button>
      <Input placeholder="Type to the agent, or hold the mic" aria-label="Message" />
      <Button size="icon" variant="ghost" aria-label="Send">
        <Send className="size-4" />
      </Button>
    </div>
  )
}

const CARD_ICON = { slots: CalendarDays, summary: CheckCircle2, advice: Stethoscope }

function Card({ c, big }: { c: View['cards'][number]; big?: boolean }) {
  const Icon = CARD_ICON[c.card]
  return (
    <section className="bg-card motion-safe:animate-in motion-safe:fade-in motion-safe:zoom-in-95 rounded-xl border p-4 shadow-sm">
      <h3 className={cn('mb-2 flex items-center gap-2 font-semibold', big && 'text-lg')}>
        <Icon className="text-primary size-4" /> {c.title}
      </h3>
      {c.card === 'slots' ? (
        <div className="flex flex-wrap gap-2">
          {c.items.map((s) => (
            <Button key={s} size="sm" variant="outline">
              {s}
            </Button>
          ))}
        </div>
      ) : (
        <ul className="text-muted-foreground space-y-1 text-sm">
          {c.items.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Details({ details }: { details: View['details'] }) {
  if (!details.length) return null
  return (
    <section className="rounded-xl border p-4">
      <h3 className="mb-2 flex items-center gap-2 font-semibold">
        <ClipboardList className="text-primary size-4" /> What I know so far
      </h3>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
        {details.map((d) => (
          <div key={d.name} className="contents motion-safe:animate-in motion-safe:fade-in">
            <dt className="text-muted-foreground">{d.name}</dt>
            <dd className="font-medium">{d.value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function Tools({ tools }: { tools: View['tools'] }) {
  return (
    <div className="flex flex-wrap gap-2">
      {tools.map((t) => (
        <span
          key={t.name}
          className={cn(
            'rounded-full border px-2 py-0.5 text-xs',
            t.status === 'running' && 'motion-safe:animate-pulse',
          )}
        >
          {t.status === 'running' ? 'Running' : 'Done'} · {t.name}
        </span>
      ))}
    </div>
  )
}

/** A: three columns. Orb and identity left, chat centre, a stacking feed of cards right. */
function VariantA({ name, v }: { name: string; v: View }) {
  return (
    <div className="grid h-full grid-cols-[320px_1fr_380px]">
      <aside className="flex flex-col items-center justify-center gap-4 border-r p-6 text-center">
        <Orb phase={v.phase} />
        <h1 className="text-2xl font-semibold">{name}</h1>
        <p className="text-muted-foreground text-sm">
          {PHASE_LABEL[v.phase]} · {v.step || 'Not started'}
        </p>
      </aside>
      <main className="flex min-h-0 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto p-6">
          <Lines lines={v.lines} />
        </div>
        <Composer />
      </main>
      <aside className="flex min-h-0 flex-col gap-3 overflow-y-auto border-l p-4">
        <Tools tools={v.tools} />
        <Details details={v.details} />
        {v.cards.map((c, i) => (
          <Card key={i} c={c} />
        ))}
        {!v.cards.length && !v.details.length && (
          <p className="text-muted-foreground text-sm">Things the agent finds or needs will show up here.</p>
        )}
      </aside>
    </div>
  )
}

/** B: immersive. A big orb owns the centre, the latest exchange as captions under it, and cards
 * float in from the right as the conversation needs them. The full transcript is a drawer. */
function VariantB({ name, v }: { name: string; v: View }) {
  const last = v.lines.slice(-2)
  return (
    <div className="relative h-full overflow-hidden">
      <div className="flex h-full flex-col items-center justify-center gap-6 pr-[400px]">
        <p className="text-muted-foreground text-sm tracking-widest uppercase">{name}</p>
        <Orb phase={v.phase} size={360} />
        <div className="max-w-xl space-y-2 text-center">
          {last.map((l, i) => (
            <p
              key={v.lines.length - last.length + i}
              className={cn(
                'motion-safe:animate-in motion-safe:fade-in',
                l.who === 'agent' ? 'text-xl font-medium' : 'text-muted-foreground',
              )}
            >
              {l.text}
            </p>
          ))}
        </div>
        <div className="w-full max-w-xl">
          <Composer />
        </div>
      </div>
      <div className="absolute inset-y-0 right-0 flex w-[400px] flex-col justify-center gap-3 p-6">
        {v.cards.slice(-2).map((c, i) => (
          <Card key={v.cards.length + i} c={c} big />
        ))}
        <Details details={v.details} />
      </div>
    </div>
  )
}

/** C: workspace. A slim orb rail, chat in the middle, and one focused panel on the right that
 * morphs to whatever matters now, with earlier panels as tabs. */
function VariantC({ name, v }: { name: string; v: View }) {
  const [pick, setPick] = useState<number | null>(null)
  const focus = pick ?? v.cards.length - 1
  const card = v.cards[focus]
  return (
    <div className="grid h-full grid-cols-[96px_minmax(0,1fr)_minmax(0,1.1fr)]">
      <aside className="flex flex-col items-center gap-3 border-r py-6">
        <Orb phase={v.phase} size={80} />
        <span className="text-muted-foreground text-[10px] uppercase">{PHASE_LABEL[v.phase]}</span>
      </aside>
      <main className="flex min-h-0 flex-col">
        <header className="border-b px-6 py-3">
          <h1 className="font-semibold">{name}</h1>
          <p className="text-muted-foreground text-xs">Now: {v.step || 'Not started'}</p>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto p-6">
          <Lines lines={v.lines} compact />
        </div>
        <Composer />
      </main>
      <aside className="bg-muted/40 flex min-h-0 flex-col border-l">
        <nav className="flex gap-1 border-b p-2" aria-label="Panels">
          {v.cards.map((c, i) => (
            <Button
              key={i}
              size="sm"
              variant={i === focus ? 'secondary' : 'ghost'}
              onClick={() => setPick(i === v.cards.length - 1 ? null : i)}
            >
              {c.title}
            </Button>
          ))}
        </nav>
        <div className="flex flex-1 flex-col justify-center gap-4 p-8">
          {card ? (
            <Card c={card} big />
          ) : (
            <p className="text-muted-foreground text-center">
              The agent will show what it is working on here.
            </p>
          )}
          <Tools tools={v.tools} />
          <Details details={v.details} />
        </div>
      </aside>
    </div>
  )
}

export function LiveChatPrototype({
  agentName,
  variant,
  setVariant,
}: {
  agentName: string
  variant: string
  setVariant: (v: string) => void
}) {
  const p = usePlayback()
  const V = variant === 'B' ? VariantB : variant === 'C' ? VariantC : VariantA
  return (
    <div className="bg-background fixed inset-0 flex flex-col">
      <div className="min-h-0 flex-1">
        <V name={agentName} v={p.view} />
      </div>
      <div className="bg-popover fixed bottom-4 left-1/2 flex -translate-x-1/2 items-center gap-2 rounded-full border px-3 py-2 shadow-lg">
        <span className="text-muted-foreground px-1 text-xs font-semibold">PROTOTYPE</span>
        {['A', 'B', 'C'].map((x) => (
          <Button
            key={x}
            size="sm"
            variant={x === variant ? 'default' : 'ghost'}
            onClick={() => setVariant(x)}
          >
            {x}
          </Button>
        ))}
        <span className="bg-border mx-1 h-5 w-px" />
        <Button
          size="icon"
          variant="ghost"
          aria-label={p.playing ? 'Pause' : 'Play'}
          onClick={() => p.setPlaying(!p.playing)}
        >
          {p.playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </Button>
        <Button size="icon" variant="ghost" aria-label="Next event" onClick={p.step}>
          <SkipForward className="size-4" />
        </Button>
        <Button size="sm" variant="ghost" onClick={p.reset}>
          Restart
        </Button>
        <span className="text-muted-foreground w-44 truncate text-xs">
          {p.at}/{SCRIPT.length} · {p.at > 0 ? SCRIPT[p.at - 1].kind : 'start'} · {p.view.phase}
        </span>
      </div>
    </div>
  )
}
