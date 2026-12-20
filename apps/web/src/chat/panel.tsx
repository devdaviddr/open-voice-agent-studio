import {
  BookOpen,
  CheckCircle2,
  ClipboardList,
  Info,
  ListChecks,
  Loader2,
  Wrench,
  XCircle,
} from 'lucide-react'
import { cn } from 'cn'
import { Button } from '@/components/ui/button'
import type { PanelCard, ShownCard } from './chat'

/** The side panel of the chat view (live-chat FR-12): what the agent found or needs, newest first. */
export function Panel({ cards, onChoice }: { cards: PanelCard[]; onChoice: (text: string) => void }) {
  return (
    <aside aria-label="What the agent is working on" className="flex min-h-0 flex-col gap-3 overflow-y-auto">
      {cards.length === 0 ? (
        <p className="text-muted-foreground text-sm">Things the agent finds or needs will show up here.</p>
      ) : (
        cards.map((card, index) => (
          <PanelCardView key={card.id} card={card} latest={index === 0} onChoice={onChoice} />
        ))
      )}
    </aside>
  )
}

function PanelCardView({
  card,
  latest,
  onChoice,
}: {
  card: PanelCard
  latest: boolean
  onChoice: (text: string) => void
}) {
  const heading = headingOf(card)
  return (
    <section
      aria-label={heading}
      aria-current={latest ? 'true' : undefined}
      className={cn(
        'motion-safe:animate-in motion-safe:fade-in rounded-xl border bg-card p-3',
        latest && 'ring-2 ring-primary/40',
      )}
    >
      <h3 className="flex items-center gap-2 font-heading text-sm font-medium">
        <PanelIcon card={card} />
        {heading}
      </h3>
      <CardBody card={card} onChoice={onChoice} />
    </section>
  )
}

function headingOf(card: PanelCard): string {
  if (card.kind === 'details') return 'What I know so far'
  if (card.kind === 'tool') return card.name
  if (card.kind === 'knowledge') return 'From your documents'
  return card.card.title
}

function PanelIcon({ card }: { card: PanelCard }) {
  if (card.kind === 'details')
    return <ClipboardList className="size-4 text-muted-foreground" aria-hidden="true" />
  if (card.kind === 'tool') return <Wrench className="size-4 text-muted-foreground" aria-hidden="true" />
  if (card.kind === 'knowledge')
    return <BookOpen className="size-4 text-muted-foreground" aria-hidden="true" />
  if (card.card.kind === 'choices')
    return <ListChecks className="size-4 text-muted-foreground" aria-hidden="true" />
  if (card.card.kind === 'notice') return <Info className="size-4 text-muted-foreground" aria-hidden="true" />
  return <CheckCircle2 className="size-4 text-muted-foreground" aria-hidden="true" />
}

function CardBody({ card, onChoice }: { card: PanelCard; onChoice: (text: string) => void }) {
  if (card.kind === 'details') {
    return (
      <dl className="mt-2 grid gap-1 text-sm">
        {card.items.map((item) => (
          <div key={item.name} className="flex justify-between gap-2">
            <dt className="text-muted-foreground">{item.name}</dt>
            <dd>{item.value}</dd>
          </div>
        ))}
      </dl>
    )
  }

  if (card.kind === 'tool') {
    return (
      <>
        <p className="mt-2 flex items-center gap-1.5 text-sm">
          {card.status === 'running' ? (
            <>
              <Loader2 className="size-4 motion-safe:animate-spin" aria-hidden="true" />
              Running…
            </>
          ) : card.status === 'done' ? (
            'Done'
          ) : (
            <>
              <XCircle className="size-4 text-muted-foreground" aria-hidden="true" />
              Failed
            </>
          )}
        </p>
        {card.summary && <p className="text-muted-foreground text-sm">{card.summary}</p>}
      </>
    )
  }

  if (card.kind === 'knowledge') {
    return (
      <>
        <p className="mt-2 text-muted-foreground text-sm">Looked up: {card.query}</p>
        <ul className="mt-1 list-disc pl-4 text-sm">
          {card.sources.map((source) => (
            <li key={source}>{source}</li>
          ))}
        </ul>
      </>
    )
  }

  return <ShownBody card={card.card} onChoice={onChoice} />
}

function ShownBody({ card, onChoice }: { card: ShownCard; onChoice: (text: string) => void }) {
  if (card.kind === 'choices') {
    return (
      <div className="mt-2 flex flex-wrap gap-2">
        {card.options.map((option, i) => (
          <Button key={i} size="sm" variant="outline" onClick={() => onChoice(option)}>
            {option}
          </Button>
        ))}
      </div>
    )
  }

  if (card.kind === 'summary') {
    return (
      <dl className="mt-2 grid gap-1 text-sm">
        {card.fields.map((field, i) => (
          <div key={i} className="flex justify-between gap-2">
            <dt className="text-muted-foreground">{field.label}</dt>
            <dd>{field.value}</dd>
          </div>
        ))}
      </dl>
    )
  }

  if (card.kind === 'list') {
    return (
      <ul className="mt-2 list-disc pl-4 text-sm">
        {card.items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    )
  }

  return <p className="mt-2 text-sm">{card.text}</p>
}
