/**
 * The chat view's pure state (live chat): session events and the local UI inputs go in,
 * what the orb, the transcript and the side panel show come out. No React, no I/O — a fold
 * the view calls on every event.
 */

import type { AgentSpec } from '@/gen/agent-spec'

export type OrbState = 'ready' | 'listening' | 'thinking' | 'speaking'

/** `note` lines are the view's own, e.g. where a call started and ended. */
export type ChatLine = { id: number; who: 'you' | 'agent' | 'note'; text: string; streaming: boolean }

/** A card the agent chose to show in the panel (show_card, live-chat FR-12). */
export type ShownCard =
  | { kind: 'choices'; title: string; options: string[] }
  | { kind: 'summary'; title: string; fields: { label: string; value: string }[] }
  | { kind: 'list'; title: string; items: string[] }
  | { kind: 'notice'; title: string; text: string }

/** One entry in the side panel; newest first, so cards[0] is the one to highlight. */
export type PanelCard =
  | { id: number; kind: 'details'; items: { name: string; value: string }[] }
  | {
      id: number
      kind: 'tool'
      callId: string
      name: string
      status: 'running' | 'done' | 'failed'
      summary: string
    }
  | { id: number; kind: 'knowledge'; query: string; sources: string[] }
  | { id: number; kind: 'shown'; card: ShownCard }

export type ChatState = {
  orb: OrbState
  /** 0..1, the audio level of whoever is speaking or listening */
  level: number
  /** replies will be read aloud */
  speakReplies: boolean
  lines: ChatLine[]
  stepId: string | null
  cards: PanelCard[]
  ended: boolean
  nextId: number
}

export type ChatInput =
  | { type: 'event'; event: Record<string, unknown> & { type: string } }
  /** the user sent a turn */
  | { type: 'sent' }
  /** push-to-talk microphone opened / closed */
  | { type: 'mic'; on: boolean }
  /** a reply started / stopped playing */
  | { type: 'audio'; playing: boolean }
  | { type: 'level'; value: number }
  /** read-aloud switched on / off */
  | { type: 'speak'; on: boolean }
  | { type: 'reset' }
  /** a line of the view's own in the transcript */
  | { type: 'note'; text: string }

export function initialChat(speakReplies = true): ChatState {
  return {
    orb: 'ready',
    level: 0,
    speakReplies,
    lines: [],
    stepId: null,
    cards: [],
    ended: false,
    nextId: 1,
  }
}

const isString = (v: unknown): v is string => typeof v === 'string'
const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null

/** null/undefined are blank, booleans read as yes/no, everything else prints as-is. */
function formatValue(v: unknown): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'boolean') return v ? 'yes' : 'no'
  return String(v)
}

function stringify(v: unknown): string {
  if (typeof v === 'string') return v
  try {
    const json = JSON.stringify(v)
    return json === undefined ? String(v) : json
  } catch {
    return String(v)
  }
}

/** Trim it, then keep it short enough to sit in a panel row. */
function cut(text: string): string {
  const trimmed = text.trim()
  return trimmed.length > 80 ? `${trimmed.slice(0, 80)}…` : trimmed
}

/** Copy only the fields of the kind we were handed; anything else is ignored. */
function shownCard(card: Record<string, unknown>): ShownCard | null {
  if (!isString(card.title)) return null
  if (!isString(card.kind)) return null
  const title = card.title
  if (card.kind === 'choices') {
    return {
      kind: 'choices',
      title,
      options: Array.isArray(card.options) ? card.options.filter(isString) : [],
    }
  }
  if (card.kind === 'summary') {
    const fields = (Array.isArray(card.fields) ? card.fields : []).reduce(
      (acc, field) =>
        isRecord(field)
          ? [...acc, { label: formatValue(field.label), value: formatValue(field.value) }]
          : acc,
      [] as { label: string; value: string }[],
    )
    return { kind: 'summary', title, fields }
  }
  if (card.kind === 'list') {
    return { kind: 'list', title, items: Array.isArray(card.items) ? card.items.filter(isString) : [] }
  }
  if (card.kind === 'notice') return { kind: 'notice', title, text: formatValue(card.text) }
  return null
}

export function nextChat(s: ChatState, input: ChatInput): ChatState {
  switch (input.type) {
    case 'sent':
      return { ...s, orb: 'thinking' }

    case 'mic':
      // Closing the mic does not settle the orb: the clip still has to be transcribed and sent.
      return { ...s, orb: input.on ? 'listening' : 'thinking' }

    case 'audio':
      if (input.playing) return { ...s, orb: 'speaking' }
      // Playback ended: go quiet, unless the user is already talking.
      return { ...s, orb: s.orb === 'listening' ? s.orb : 'ready', level: 0 }

    case 'level': {
      const raw = Number(input.value)
      return { ...s, level: Number.isFinite(raw) ? Math.min(1, Math.max(0, raw)) : 0 }
    }

    case 'speak':
      return { ...s, speakReplies: input.on }

    case 'reset':
      return initialChat(s.speakReplies)

    case 'note':
      return {
        ...s,
        lines: [...s.lines, { id: s.nextId, who: 'note', text: input.text, streaming: false }],
        nextId: s.nextId + 1,
      }

    case 'event':
      return applyEvent(s, input.event)
  }
}

function applyEvent(s: ChatState, e: Record<string, unknown> & { type: string }): ChatState {
  switch (e.type) {
    case 'user_message': {
      if (!isString(e.text)) return s
      return {
        ...s,
        orb: 'thinking',
        lines: [...s.lines, { id: s.nextId, who: 'you', text: e.text, streaming: false }],
        nextId: s.nextId + 1,
      }
    }

    case 'token': {
      if (!isString(e.text)) return s
      const last = s.lines[s.lines.length - 1]
      if (last && last.who === 'agent' && last.streaming) {
        // Tokens stitch into the reply already on screen instead of starting a new line.
        return { ...s, lines: [...s.lines.slice(0, -1), { ...last, text: last.text + e.text }] }
      }
      return {
        ...s,
        lines: [...s.lines, { id: s.nextId, who: 'agent', text: e.text, streaming: true }],
        nextId: s.nextId + 1,
      }
    }

    case 'assistant_message': {
      if (!isString(e.text)) return s
      const last = s.lines[s.lines.length - 1]
      // Read-aloud on: the voice is about to start, so the orb stays thinking (or keeps speaking).
      const orb = s.speakReplies ? (s.orb === 'speaking' ? 'speaking' : 'thinking') : 'ready'
      if (last && last.who === 'agent' && last.streaming) {
        return { ...s, orb, lines: [...s.lines.slice(0, -1), { ...last, text: e.text, streaming: false }] }
      }
      return {
        ...s,
        orb,
        lines: [...s.lines, { id: s.nextId, who: 'agent', text: e.text, streaming: false }],
        nextId: s.nextId + 1,
      }
    }

    case 'node_enter': {
      if (e.node_id === null || e.node_id === undefined) return s
      return { ...s, stepId: isString(e.node_id) ? e.node_id : String(e.node_id) }
    }

    case 'variable_set': {
      if (!isString(e.name)) return s
      const value = formatValue(e.value)
      const index = s.cards.findIndex((c) => c.kind === 'details')
      if (index === -1) {
        return {
          ...s,
          cards: [{ id: s.nextId, kind: 'details', items: [{ name: e.name, value }] }, ...s.cards],
          nextId: s.nextId + 1,
        }
      }
      const card = s.cards[index]
      if (card.kind !== 'details') return s
      const items = card.items.some((i) => i.name === e.name)
        ? card.items.map((i) => (i.name === e.name ? { ...i, value } : i))
        : [...card.items, { name: e.name, value }]
      // The details card is a running list, so it always surfaces at the front.
      return { ...s, cards: [{ ...card, items }, ...s.cards.filter((c) => c.id !== card.id)] }
    }

    case 'tool_call': {
      if (!isString(e.call_id)) return s // built-in tools carry no call_id: not panel material
      return {
        ...s,
        cards: [
          {
            id: s.nextId,
            kind: 'tool',
            callId: e.call_id,
            name: isString(e.name) ? e.name : 'tool',
            status: 'running',
            summary: '',
          },
          ...s.cards,
        ],
        nextId: s.nextId + 1,
      }
    }

    case 'tool_result': {
      if (!isString(e.call_id)) return s
      const callId = e.call_id
      const index = s.cards.findIndex((c) => c.kind === 'tool' && c.callId === callId)
      if (index === -1) return s
      const card = s.cards[index]
      if (card.kind !== 'tool') return s
      const ok = e.ok === true
      const raw = ok
        ? stringify(e.result ?? '')
        : e.error !== undefined && e.error !== null
          ? stringify(e.error)
          : stringify(e.status ?? '')
      return {
        ...s,
        cards: [
          { ...card, status: ok ? 'done' : 'failed', summary: cut(raw) },
          ...s.cards.filter((c) => c.id !== card.id),
        ],
      }
    }

    case 'knowledge': {
      const results = Array.isArray(e.results) ? e.results : []
      const sources: string[] = []
      for (const hit of results) {
        if (isRecord(hit) && isString(hit.source) && !sources.includes(hit.source)) sources.push(hit.source)
      }
      if (!sources.length) return s
      return {
        ...s,
        cards: [
          { id: s.nextId, kind: 'knowledge', query: isString(e.query) ? e.query : '', sources },
          ...s.cards,
        ],
        nextId: s.nextId + 1,
      }
    }

    case 'card': {
      if (!isRecord(e.card)) return s
      const shown = shownCard(e.card)
      if (!shown) return s
      return { ...s, cards: [{ id: s.nextId, kind: 'shown', card: shown }, ...s.cards], nextId: s.nextId + 1 }
    }

    case 'ended':
      return { ...s, ended: true, orb: 'ready', level: 0 }

    default:
      return s
  }
}

/** What the orb's state reads as, under it and for screen readers (live-chat FR-10, FR-18). */
export const ORB_LABEL: Record<OrbState, string> = {
  ready: 'Ready',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
}

/** Step id → its name, from the live version's flow. */
export function stepLabels(spec: AgentSpec | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  for (const n of spec?.graph.nodes ?? []) {
    const label = (n.data as { label?: unknown }).label
    if (typeof label === 'string') out[n.id] = label
  }
  return out
}

/** How much the orb grows: with the measured level while someone is talking, at rest otherwise (FR-9). */
export function orbScale(state: OrbState, level: number): number {
  if (state !== 'speaking' && state !== 'listening') return 1
  return 1 + Math.min(1, Math.max(0, level)) * 0.3
}
