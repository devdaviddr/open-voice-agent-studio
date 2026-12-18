import type { SimulatedCallEnd } from '@/api/simulated-caller'
import type { VoiceFeedItem } from '@/api/voice'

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

export type StageMessage = {
  /** The stored event's seq: a line is never shown twice. */
  id: number
  side: 'caller' | 'agent'
  text: string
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
}

export const STAGE_IDLE: StageState = {
  caller: null,
  status: 'idle',
  messages: [],
  speaking: { caller: false, agent: false },
  turn: 0,
  ending: null,
}

export type StageInput =
  | { type: 'start'; caller: CallerCard }
  | { type: 'reset' }
  | { type: 'status'; status: CallStatus }
  | { type: 'feed'; item: VoiceFeedItem }
  | { type: 'callerLine'; turn: number }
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
      return { ...s, turn: input.turn }
    case 'callerSpeaking':
      return { ...s, speaking: { ...s.speaking, caller: input.on } }
    case 'agentSpeaking':
      return { ...s, speaking: { ...s.speaking, agent: input.on } }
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
        const side = item.kind === 'user' ? 'caller' : 'agent'
        return { ...s, messages: [...s.messages, { id: item.seq, side, text: item.text }] }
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
