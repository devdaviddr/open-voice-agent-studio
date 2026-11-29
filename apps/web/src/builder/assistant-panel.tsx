import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useReactFlow } from '@xyflow/react'
import {
  BookOpenText,
  Check,
  Loader2,
  Mic,
  RotateCcw,
  Send,
  Sparkles,
  Square,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { cn } from 'cn'
import {
  StaleProposalError,
  acceptProposal,
  assistantIntent,
  clearThread,
  openAssistantStream,
  rejectProposal,
  threadQuery,
  type ProposalOut,
} from '@/api/assistant'
import type { AgentSpec } from '@/gen/agent-spec'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Textarea } from '@/components/ui/textarea'
import type { ToolAuth } from '@/gen/api'
import { ProposalConnections } from './proposal-connections'
import { stepLinks } from './step-links'
import { useBuilder, type Proposal } from './store'
import { usePushToTalk } from './use-push-to-talk'

type Plan = { steps?: string[]; variables?: string[]; uses?: string[] }
type Message = {
  role: 'user' | 'assistant' | 'error'
  text: string
  quickReplies?: string[]
  plan?: Plan | null
  proposalId?: string | null
}

const toProposal = (p: ProposalOut | (Record<string, unknown> & { id: string })): Proposal => ({
  id: String(p.id),
  baseRevision: Number(p.base_revision),
  spec: p.spec as AgentSpec,
  summary: (p.summary as string[]) ?? [],
  issues: ((p.issues as { code: string; message: string }[]) ?? []).map((i) => ({
    code: i.code,
    message: i.message,
  })),
  draftedTools: ((p.drafted_tools as (string | { name: string })[]) ?? []).map((t) =>
    typeof t === 'string' ? t : t.name,
  ),
  needsConnections: ((p.needs_connections as string[] | undefined) ?? []).filter(
    (x): x is ToolAuth['connection'] => x === 'google' || x === 'notion',
  ),
})

/** The builder assistant (spec/builder-assistant): chat, plans and proposals to review. */
export function AssistantPanel({ agentId, onClose }: { agentId: string; onClose: () => void }) {
  // Always refetch on open: the cached thread may predate the last conversation.
  const { data: thread, isFetchedAfterMount } = useQuery({
    ...threadQuery(agentId),
    refetchOnMount: 'always',
  })
  const qc = useQueryClient()
  const proposal = useBuilder((s) => s.proposal)
  const revision = useBuilder((s) => s.revision)
  const [messages, setMessages] = useState<Message[]>([])
  const [text, setText] = useState('')
  const [thinking, setThinking] = useState(false)
  const [stale, setStale] = useState(false)
  const ws = useRef<WebSocket | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  // Load the stored conversation and any open proposal once.
  const loaded = useRef(false)
  useEffect(() => {
    if (!thread || !isFetchedAfterMount || loaded.current) return
    loaded.current = true
    setMessages(
      thread.messages.map((m) => ({
        role: m.role === 'assistant' ? 'assistant' : 'user',
        text: m.text,
        quickReplies: m.quick_replies,
        plan: m.plan as Plan | null,
        proposalId: m.proposal_id ? String(m.proposal_id) : null,
      })),
    )
    useBuilder.getState().setProposal(thread.open_proposal ? toProposal(thread.open_proposal) : null)
    // From "New agent → Describe it": the description is the first message (FR-1, FR-2).
    const brief = assistantIntent.take(agentId)
    if (brief) void send(brief)
  }, [thread, isFetchedAfterMount]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    // Braces matter: newer browsers return a Promise from scrollIntoView, and an effect must
    // return nothing or a cleanup function.
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [messages, thinking])
  useEffect(
    () => () => {
      ws.current?.close()
    },
    [],
  )

  // FR-6: a proposal made against an older revision is out of date.
  const outOfDate = !!proposal && (stale || proposal.baseRevision !== revision)

  const language = useBuilder((s) => s.meta.settings?.language)
  const mic = usePushToTalk({
    language,
    onText: (t) => void send(t),
    onError: (message) => setMessages((xs) => [...xs, { role: 'error', text: message }]),
  })

  async function connect(): Promise<WebSocket> {
    if (ws.current && ws.current.readyState === WebSocket.OPEN) return ws.current
    const socket = await openAssistantStream(agentId)
    ws.current = socket
    socket.onmessage = (m) => {
      const e = JSON.parse(m.data as string) as Record<string, unknown>
      if (e.type === 'thinking') setThinking(true)
      else if (e.type === 'message') {
        setThinking(false)
        setMessages((xs) => [
          ...xs,
          {
            role: 'assistant',
            text: String(e.text ?? ''),
            quickReplies: (e.quick_replies as string[]) ?? [],
            plan: (e.plan as Plan | null) ?? null,
            proposalId: (e.proposal_id as string | null) ?? null,
          },
        ])
      } else if (e.type === 'proposal') {
        setStale(false)
        useBuilder.getState().setProposal(toProposal(e as Record<string, unknown> & { id: string }))
      } else if (e.type === 'error') {
        setThinking(false)
        setMessages((xs) => [...xs, { role: 'error', text: String(e.message) }])
      }
    }
    socket.onclose = () => setThinking(false)
    await new Promise<void>((resolve, reject) => {
      socket.onopen = () => resolve()
      socket.onerror = () => reject(new Error('The assistant is not reachable.'))
    })
    return socket
  }

  async function send(value: string) {
    const t = value.trim()
    if (!t || thinking) return
    setMessages((xs) => [...xs, { role: 'user', text: t }])
    setText('')
    try {
      ;(await connect()).send(JSON.stringify({ type: 'user_message', text: t }))
    } catch (e) {
      setMessages((xs) => [...xs, { role: 'error', text: (e as Error).message }])
    }
  }

  async function accept(p: Proposal) {
    try {
      const spec = await acceptProposal(agentId, p.id)
      useBuilder.getState().applySpec(spec)
      if (p.draftedTools.length) void qc.invalidateQueries({ queryKey: ['tools'] })
      toast.success('Applied. Undo reverts it.')
    } catch (e) {
      if (e instanceof StaleProposalError) setStale(true)
      else toast.error((e as Error).message)
    }
  }

  async function reject(p: Proposal) {
    await rejectProposal(agentId, p.id).catch(() => {})
    useBuilder.getState().setProposal(null)
  }

  async function clear() {
    await clearThread(agentId)
    useBuilder.getState().setProposal(null)
    setMessages([])
    void qc.invalidateQueries({ queryKey: threadQuery(agentId).queryKey })
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <Sparkles className="size-4 text-violet-500" aria-hidden />
        <span className="text-sm font-medium">Assistant</span>
        <Button
          variant="ghost"
          size="sm"
          className="ml-auto"
          disabled={thinking}
          onClick={() => void send('Explain this flow')}
        >
          <BookOpenText className="size-3.5" /> Explain
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Clear the conversation"
          onClick={() => void clear()}
        >
          <Trash2 className="size-4" />
        </Button>
        <Button variant="ghost" size="icon-sm" aria-label="Close assistant" onClick={onClose}>
          <X className="size-4" />
        </Button>
      </div>
      <ScrollArea className="min-h-0 flex-1">
        <div className="flex flex-col gap-3 p-4" aria-live="polite">
          {messages.length === 0 && (
            <p className="text-muted-foreground text-sm">
              Describe what you want, like “also ask for their email” or “add a step for billing questions”.
              Changes appear on the canvas for you to accept.
            </p>
          )}
          {messages.map((m, i) => (
            <div
              key={i}
              className={cn('flex flex-col gap-1.5', m.role === 'user' ? 'items-end' : 'items-start')}
            >
              <div
                className={cn(
                  'max-w-[92%] rounded-2xl px-3 py-2 text-sm whitespace-pre-wrap',
                  m.role === 'user' && 'bg-primary text-primary-foreground rounded-br-sm',
                  m.role === 'assistant' && 'bg-muted rounded-bl-sm',
                  m.role === 'error' && 'text-destructive px-0 py-0 font-mono text-[11px]',
                )}
              >
                {m.role === 'assistant' ? <LinkedText text={m.text} /> : m.text}
              </div>
              {m.plan && (
                <PlanCard
                  plan={m.plan}
                  onBuild={
                    i === messages.length - 1 && !thinking && !proposal
                      ? () => void send('Yes, build it.')
                      : undefined
                  }
                />
              )}
              {m.proposalId && proposal?.id === m.proposalId && (
                <ProposalCard
                  proposal={proposal}
                  outOfDate={outOfDate}
                  onAccept={() => void accept(proposal)}
                  onReject={() => void reject(proposal)}
                  onRedo={() => void send('Please redo that change on the current draft.')}
                />
              )}
              {i === messages.length - 1 && m.role === 'assistant' && !!m.quickReplies?.length && (
                <div className="flex flex-wrap gap-1.5">
                  {m.quickReplies.map((q) => (
                    <Button
                      key={q}
                      variant="outline"
                      size="xs"
                      onClick={() => void send(q)}
                      disabled={thinking}
                    >
                      {q}
                    </Button>
                  ))}
                </div>
              )}
            </div>
          ))}
          {proposal && !messages.some((m) => m.proposalId === proposal.id) && (
            <ProposalCard
              proposal={proposal}
              outOfDate={outOfDate}
              onAccept={() => void accept(proposal)}
              onReject={() => void reject(proposal)}
              onRedo={() => void send('Please redo that change on the current draft.')}
            />
          )}
          {thinking && (
            <p className="text-muted-foreground flex items-center gap-1.5 text-xs">
              <Loader2 className="size-3 animate-spin" /> Thinking…
            </p>
          )}
          <div ref={bottom} />
        </div>
      </ScrollArea>
      <form
        className="flex gap-2 border-t p-3"
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          void send(text)
        }}
      >
        <Textarea
          aria-label="Message the assistant"
          placeholder="Ask for a change…"
          rows={2}
          className="min-h-0 resize-none text-sm"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void send(text)
            }
          }}
        />
        <Button
          type="button"
          size="icon"
          variant={mic.state === 'recording' ? 'destructive' : 'outline'}
          aria-label={mic.state === 'recording' ? 'Stop and send' : 'Talk to the assistant'}
          aria-pressed={mic.state === 'recording'}
          disabled={thinking || mic.state === 'transcribing'}
          onClick={() => (mic.state === 'recording' ? mic.stop() : void mic.start())}
        >
          {mic.state === 'recording' ? (
            <Square className="size-3.5 fill-current" />
          ) : mic.state === 'transcribing' ? (
            <Loader2 className="size-4 animate-spin" />
          ) : (
            <Mic className="size-4" />
          )}
        </Button>
        <Button
          type="submit"
          size="icon"
          aria-label="Send to the assistant"
          disabled={!text.trim() || thinking}
        >
          <Send className="size-4" />
        </Button>
      </form>
    </div>
  )
}

/** Assistant text with [[node]] references as links that select the step (FR-9). */
function LinkedText({ text }: { text: string }) {
  const nodes = useBuilder((s) => s.nodes)
  const { fitView } = useReactFlow()
  const labels = Object.fromEntries(
    nodes.map((n) => [n.id, String((n.data as { label?: string }).label ?? n.type)]),
  )
  return (
    <>
      {stepLinks(text, labels).map((part, i) =>
        'nodeId' in part ? (
          <button
            key={i}
            type="button"
            className="font-medium underline decoration-dotted underline-offset-2"
            onClick={() => {
              useBuilder.getState().select({ nodes: [part.nodeId] })
              void fitView({ nodes: [{ id: part.nodeId }], duration: 300, maxZoom: 1.2 })
            }}
          >
            {part.label}
          </button>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  )
}

function PlanCard({ plan, onBuild }: { plan: Plan; onBuild?: () => void }) {
  const rows: [string, string[] | undefined][] = [
    ['Steps', plan.steps],
    ['Variables', plan.variables],
    ['Uses', plan.uses],
  ]
  return (
    <div className="w-full rounded-lg border p-3 text-xs" role="group" aria-label="Plan">
      <p className="mb-1.5 font-medium">Plan</p>
      {rows
        .filter(([, items]) => items?.length)
        .map(([title, items]) => (
          <div key={title} className="mb-1">
            <span className="text-muted-foreground">{title}: </span>
            {items!.join(' · ')}
          </div>
        ))}
      {onBuild && (
        <Button size="sm" className="mt-2" onClick={onBuild}>
          <Sparkles className="size-3.5" /> Build it
        </Button>
      )}
    </div>
  )
}

function ProposalCard({
  proposal,
  outOfDate,
  onAccept,
  onReject,
  onRedo,
}: {
  proposal: Proposal
  outOfDate: boolean
  onAccept: () => void
  onReject: () => void
  onRedo: () => void
}) {
  return (
    <div
      className="w-full rounded-lg border border-violet-500/40 bg-violet-500/5 p-3 text-xs"
      role="group"
      aria-label="Proposed changes"
    >
      <p className="mb-1.5 flex items-center gap-1.5 font-medium">
        Proposed changes
        {outOfDate && <Badge variant="outline">out of date</Badge>}
      </p>
      <ul className="mb-2 list-disc space-y-0.5 pl-4">
        {proposal.summary.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {proposal.needsConnections.length > 0 && <ProposalConnections needs={proposal.needsConnections} />}
      {proposal.issues.length > 0 && (
        <div className="mb-2 flex flex-col gap-1 text-amber-700 dark:text-amber-400">
          {proposal.issues.map((issue) => (
            <p key={issue.code + issue.message} className="flex gap-1">
              <TriangleAlert className="mt-px size-3 shrink-0" /> {issue.message}
            </p>
          ))}
        </div>
      )}
      {outOfDate ? (
        <div className="flex flex-col gap-2">
          <p className="text-muted-foreground">The draft changed since this was proposed.</p>
          <Button size="sm" variant="outline" onClick={onRedo}>
            <RotateCcw className="size-3.5" /> Redo it on the current draft
          </Button>
        </div>
      ) : (
        <div className="flex gap-2">
          <Button size="sm" onClick={onAccept}>
            <Check className="size-3.5" /> Accept
          </Button>
          <Button size="sm" variant="outline" onClick={onReject}>
            <X className="size-3.5" /> Reject
          </Button>
        </div>
      )}
    </div>
  )
}
