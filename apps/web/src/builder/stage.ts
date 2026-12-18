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

export type StageMessage = {
  /** The stored event's seq: a line is never shown twice. */
  id: number
  side: 'caller' | 'agent'
  /** A caller line as the caller said it; otherwise the stored text. */
  text: string
  /** What Whisper heard, only when it differs from what the caller said (FR-8). */
  heardAs?: string
  /** An agent reply's turn latency by stage; a stage that was not timed is null (FR-7). */
  latency?: TurnMs
}

export type StageState = {
  caller: CallerCard | null
  status: CallStatus
  messages: StageMessage[]
  speaking: { caller: boolean; agent: boolean }
  /** Caller lines said so far. */
  turn: number
  /** How the call ended, once it has. */
  ending: SimulatedCallEnd | null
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
        if (s.messages.some((m) => m.id === item.seq)) return s
        if (item.kind === 'agent')
          return {
            ...s,
            messages: [...s.messages, { id: item.seq, side: 'agent', text: item.text }],
            hops: withHops(s.hops, 'model', 'kokoro'),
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
            { id: item.seq, side: 'caller', text: said ?? item.text, ...(heardAs && { heardAs: item.text }) },
          ],
          hops: withHops(s.hops, 'caller_voice', 'call_audio', 'whisper', 'model'),
        }
      }
      if (item.kind === 'latency') {
        // A turn's latency closes it: it belongs to the reply it produced.
        const i = s.messages.findLastIndex((m) => m.side === 'agent')
        if (i < 0 || s.messages[i].latency) return s
        return {
          ...s,
          messages: s.messages.map((m, j) => (j === i ? { ...m, latency: item.ms } : m)),
        }
      }
      // The agent ended the call itself (a simulated caller reports its own endings).
      if (item.kind === 'event' && item.event.type === 'ended' && !s.ending)
        return { ...s, ending: 'agent_ended' }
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

/** The hops passed so far, plus these, in journey order and without repeats. */
function withHops(have: Hop[], ...more: Hop[]): Hop[] {
  const all = new Set([...have, ...more])
  return HOPS.filter((h) => all.has(h))
}
