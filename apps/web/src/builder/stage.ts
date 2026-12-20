import type { SimulatedCallEnd } from '@/api/simulated-caller'
import type { TurnMs, VoiceFeedItem } from '@/api/voice'

/**
 * The demo stage's reducer (demo-stage plan §2): a pure fold of what the call tells the browser
 * into what the stage draws. Both layouts render from its output and own no call logic.
 */

export type CallStatus = 'idle' | 'connecting' | 'live' | 'ended'

/** Who the caller is, for the left side of the stage (FR-6). */
export type CallerCard = {
  /** The scenario's name. */
  name: string
  /** The caller's Kokoro voice. */
  voice: string
  kind: 'scripted' | 'persona'
  /** A persona's goal, or a script's first line. */
  goal: string
  /** Caller lines before the caller hangs up. */
  total: number
}

/** The hops a line passes between the two voices, in order (FR-7). */
export const HOPS = ['caller_voice', 'call_audio', 'whisper', 'model', 'kokoro', 'agent_voice'] as const
export type Hop = (typeof HOPS)[number]

/** A workspace tool call, as the console's tool row shows it (FR-10). */
export type ToolCard = {
  callId: string
  name: string
  args: Record<string, unknown>
  mock: boolean
  /** Undefined while the call is pending. */
  ok?: boolean
  status?: string | number
  latencyMs?: number
  error?: string | null
}

export type StageMessage = {
  /** The stored event's seq: a line is never shown twice. */
  id: number
  /** A spoken line, a workspace tool call or a knowledge lookup (the last two sit on the agent's side). */
  kind: 'line' | 'tool' | 'knowledge'
  side: 'caller' | 'agent'
  /** The step active when this was said or heard (FR-13). */
  nodeId?: string
  tool?: ToolCard
  /** A knowledge lookup's query and how many passages it found. */
  knowledge?: { query: string; results: number }
  /** A caller line as the caller said it; otherwise the stored text. */
  text: string
  /** What Whisper heard, only when it differs from what the caller said (FR-8). */
  heardAs?: string
  /** The stored transcripts of one caller turn: Whisper may deliver a turn in several (FR-8). */
  parts?: { seq: number; text: string }[]
  /** What the caller said, when the stage was told; kept so a later transcript can still be compared. */
  saidText?: string
  /** An agent reply's turn latency by stage; a stage that was not timed is null (FR-7). */
  latency?: TurnMs
}

/** One thing the agent did, in the order it happened (FR-14). */
export type TickerItem =
  | { id: number; kind: 'step'; nodeId: string }
  | { id: number; kind: 'branch'; edgeId: string; condition: string }
  | { id: number; kind: 'detail'; name: string; value: unknown }
  | { id: number; kind: 'tool'; name: string; ok: boolean; status: string | number; latencyMs: number }

export type StageState = {
  caller: CallerCard | null
  status: CallStatus
  messages: StageMessage[]
  speaking: { caller: boolean; agent: boolean }
  /** Caller lines said so far. */
  turn: number
  /** How the call ended, once it has. */
  ending: SimulatedCallEnd | null
  /** Steps entered, branches taken, details collected and tool results, oldest first. */
  ticker: TickerItem[]
  /** The step the agent is on, from `node_enter`: what a line is tagged with (FR-13). */
  node: string | null
  /** The outcome the agent ended the call with, when it did. */
  outcome: string | null
  /** What the agent has collected so far, in the order it was first set (FR-9). */
  details: { name: string; value: unknown }[]
  /** Caller lines said but not yet matched to what Whisper stored, oldest first. */
  said: string[]
  /** The hops the current line has passed so far (FR-7). */
  hops: Hop[]
}

export const STAGE_IDLE: StageState = {
  caller: null,
  status: 'idle',
  messages: [],
  speaking: { caller: false, agent: false },
  turn: 0,
  ending: null,
  ticker: [],
  node: null,
  outcome: null,
  details: [],
  said: [],
  hops: [],
}

export type StageInput =
  | { type: 'start'; caller: CallerCard }
  | { type: 'reset' }
  | { type: 'status'; status: CallStatus }
  | { type: 'feed'; item: VoiceFeedItem }
  | { type: 'callerLine'; text: string; turn: number }
  | { type: 'callerSpeaking'; on: boolean }
  | { type: 'agentSpeaking'; on: boolean }
  | { type: 'finished'; reason: SimulatedCallEnd }

export function nextStage(s: StageState, input: StageInput): StageState {
  switch (input.type) {
    case 'start':
      return { ...STAGE_IDLE, caller: input.caller, status: 'connecting' }
    case 'reset':
      return STAGE_IDLE
    case 'status':
      return { ...s, status: input.status }
    case 'callerLine':
      return { ...s, turn: input.turn, said: [...s.said, input.text] }
    case 'callerSpeaking':
      // A new line starts its journey; it reaches Whisper once the caller's audio is over.
      return {
        ...s,
        speaking: { ...s.speaking, caller: input.on },
        hops: input.on ? ['caller_voice'] : withHops(s.hops, 'caller_voice', 'call_audio', 'whisper'),
      }
    case 'agentSpeaking':
      return {
        ...s,
        speaking: { ...s.speaking, agent: input.on },
        hops: input.on ? withHops(s.hops, 'kokoro', 'agent_voice') : s.hops,
      }
    case 'finished':
      return {
        ...s,
        ending: s.ending ?? input.reason,
        speaking: { caller: false, agent: false },
      }
    case 'feed': {
      const item = input.item
      if (item.kind === 'user' || item.kind === 'agent') {
        if (s.messages.some((m) => m.id === item.seq || m.parts?.some((p) => p.seq === item.seq))) return s
        if (item.kind === 'agent')
          return {
            ...s,
            messages: [
              ...s.messages,
              { id: item.seq, kind: 'line', side: 'agent', text: item.text, ...at(s) },
            ],
            hops: withHops(s.hops, 'model', 'kokoro'),
          }
        // More transcript for the turn already on the stage (Whisper delivers a long line in
        // pieces): it updates that one line, never adds another (FR-8).
        const last = s.messages.at(-1)
        if (last && last.kind === 'line' && last.side === 'caller' && s.said.length === 0) {
          const parts = [
            ...(last.parts ?? [{ seq: last.id, text: last.text }]),
            { seq: item.seq, text: item.text },
          ]
          const heard = joinParts(parts.map((p) => p.text))
          const saidText = last.saidText
          const differs = saidText !== undefined && normalise(saidText) !== normalise(heard)
          const merged: StageMessage = {
            ...last,
            parts,
            text: saidText ?? heard,
            heardAs: differs ? heard : undefined,
          }
          if (!differs) delete merged.heardAs
          return { ...s, messages: [...s.messages.slice(0, -1), merged] }
        }
        // The caller's line is paired with the next stored one (plan §2); with none said, the
        // stored text is all there is and it shows as said.
        const [said, ...rest] = s.said
        const heardAs = said !== undefined && normalise(said) !== normalise(item.text)
        return {
          ...s,
          said: rest,
          messages: [
            ...s.messages,
            {
              id: item.seq,
              kind: 'line',
              side: 'caller',
              ...at(s),
              text: said ?? item.text,
              parts: [{ seq: item.seq, text: item.text }],
              ...(said !== undefined && { saidText: said }),
              ...(heardAs && { heardAs: item.text }),
            },
          ],
          hops: withHops(s.hops, 'caller_voice', 'call_audio', 'whisper', 'model'),
        }
      }
      if (item.kind === 'latency') {
        // A turn's latency closes it: it belongs to the reply it produced.
        const i = s.messages.findLastIndex((m) => m.kind === 'line' && m.side === 'agent')
        if (i < 0 || s.messages[i].latency) return s
        return {
          ...s,
          messages: s.messages.map((m, j) => (j === i ? { ...m, latency: item.ms } : m)),
        }
      }
      if (item.kind === 'event') return nextEvent(s, item.seq, item.event)
      return s
    }
    default:
      return s
  }
}

const normalise = (t: string) =>
  t
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, '')
    .replace(/\s+/g, ' ')
    .trim()

/**
 * One turn's transcripts as one line. A transcript that contains the one before it replaces it
 * (a growing partial); one already contained is dropped; anything else continues the line.
 */
function joinParts(parts: string[]): string {
  return parts.reduce((heard, part) => {
    if (!heard) return part
    const [h, p] = [normalise(heard), normalise(part)]
    if (p.includes(h)) return part
    if (h.includes(p)) return heard
    return `${heard} ${part}`
  }, '')
}

/** The hops passed so far, plus these, in journey order and without repeats. */
function withHops(have: Hop[], ...more: Hop[]): Hop[] {
  const all = new Set([...have, ...more])
  return HOPS.filter((h) => all.has(h))
}

/** Engine events the stage shows: collected details, tool calls, knowledge lookups, the end. */
function nextEvent(s: StageState, seq: number, e: Record<string, unknown>): StageState {
  switch (e.type) {
    case 'node_enter':
      return {
        ...s,
        node: String(e.node_id),
        ticker: tick(s, { id: seq, kind: 'step', nodeId: String(e.node_id) }),
      }
    case 'edge':
      return {
        ...s,
        ticker: tick(s, {
          id: seq,
          kind: 'branch',
          edgeId: String(e.edge_id),
          condition: conditionText(e.condition),
        }),
      }
    case 'variable_set': {
      // A rejected value never gets here: it arrives as `variable_rejected`, which is not shown (FR-9).
      const name = String(e.name)
      const has = s.details.some((d) => d.name === name)
      const details = has
        ? s.details.map((d) => (d.name === name ? { name, value: e.value } : d))
        : [...s.details, { name, value: e.value }]
      return { ...s, details, ticker: tick(s, { id: seq, kind: 'detail', name, value: e.value }) }
    }
    case 'tool_call': {
      // Only workspace tools carry a call_id; built-ins have no card (as in the console).
      if (!e.call_id || s.messages.some((m) => m.id === seq)) return s
      const tool: ToolCard = {
        callId: String(e.call_id),
        name: String(e.name),
        args: (e.arguments as Record<string, unknown> | undefined) ?? {},
        mock: Boolean(e.mock),
      }
      return {
        ...s,
        messages: [...s.messages, { id: seq, kind: 'tool', side: 'agent', text: '', tool, ...at(s) }],
      }
    }
    case 'tool_result': {
      if (!e.call_id) return s
      const called = s.messages.find((m) => m.tool?.callId === e.call_id)?.tool
      return {
        ...s,
        ticker: tick(s, {
          id: seq,
          kind: 'tool',
          name: called?.name ?? String(e.name ?? 'tool'),
          ok: Boolean(e.ok),
          status: e.status as string | number,
          latencyMs: Number(e.latency_ms ?? 0),
        }),
        messages: s.messages.map((m) => {
          const t = m.tool
          if (!t || t.callId !== e.call_id || t.status !== undefined) return m
          return {
            ...m,
            tool: {
              ...t,
              ok: Boolean(e.ok),
              status: e.status as string | number,
              latencyMs: Number(e.latency_ms ?? 0),
              error: (e.error as string | null | undefined) ?? null,
              mock: Boolean(e.mock ?? t.mock),
            },
          }
        }),
      }
    }
    case 'knowledge': {
      if (s.messages.some((m) => m.id === seq)) return s
      const results = Array.isArray(e.results) ? e.results.length : 0
      const knowledge = { query: String(e.query ?? ''), results }
      return {
        ...s,
        messages: [
          ...s.messages,
          { id: seq, kind: 'knowledge', side: 'agent', text: '', knowledge, ...at(s) },
        ],
      }
    }
    case 'ended':
      // The agent ended the call itself (a simulated caller reports its own endings).
      return {
        ...s,
        ending: s.ending ?? 'agent_ended',
        outcome: typeof e.outcome === 'string' ? e.outcome : s.outcome,
      }
    default:
      return s
  }
}

/** The step a new line belongs to: the one active now. */
const at = (s: StageState) => (s.node ? { nodeId: s.node } : {})

/** Adds a ticker item once, however often the event is polled. */
const tick = (s: StageState, item: TickerItem) =>
  s.ticker.some((t) => t.id === item.id) ? s.ticker : [...s.ticker, item]

/** The condition a branch took: an LLM condition's text, a CEL expression, else or always (FR-14). */
function conditionText(c: unknown): string {
  const cond = c as { kind?: string; text?: string; expr?: string } | null | undefined
  if (!cond) return 'always'
  if (cond.kind === 'llm') return cond.text ?? ''
  if (cond.kind === 'cel') return cond.expr ?? ''
  return 'else'
}
