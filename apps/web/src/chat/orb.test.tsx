import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { levelOf, watchLevel, type LevelContext } from './audio-level'
import { initialChat, nextChat, orbScale, type ChatInput } from './chat'
import { Orb } from './orb'

const scaleOf = () => screen.getByRole('img').style.getPropertyValue('--orb-scale')

describe('orb', () => {
  it('goes ready, listening, thinking, speaking, ready (live-chat AC-6)', () => {
    const inputs: ChatInput[] = [
      { type: 'mic', on: true },
      { type: 'mic', on: false },
      { type: 'event', event: { type: 'user_message', text: 'Hi' } },
      { type: 'event', event: { type: 'assistant_message', text: 'Hello' } },
      { type: 'audio', playing: true },
      { type: 'audio', playing: false },
    ]
    let s = initialChat()
    const states = [s]
    for (const i of inputs) states.push((s = nextChat(s, i)))
    const seen = states.map((s) => s.orb).filter((o, n, all) => o !== all[n - 1])
    expect(seen).toEqual(['ready', 'listening', 'thinking', 'speaking', 'ready'])
  })

  it('follows the level while speaking and rests when ready (live-chat AC-7)', () => {
    const series = [0, 0.4, 1, 0.2]
    expect(series.map((l) => orbScale('speaking', l))).toEqual([1, 1.12, 1.3, 1.06])
    expect(series.map((l) => orbScale('ready', l))).toEqual([1, 1, 1, 1])
    expect(orbScale('thinking', 1)).toBe(1)

    const { rerender } = render(<Orb state="speaking" level={0.5} />)
    expect(screen.getByRole('img', { name: 'Speaking' })).toBeInTheDocument()
    expect(scaleOf()).toBe('1.15')
    rerender(<Orb state="ready" level={0.5} />)
    expect(screen.getByRole('img', { name: 'Ready' })).toBeInTheDocument()
    expect(scaleOf()).toBe('1')
  })
})

describe('audio level', () => {
  afterEach(() => vi.useRealTimers())

  it('is 0 for silence and grows with loudness, capped at 1 (live-chat FR-9)', () => {
    expect(levelOf(new Uint8Array(64).fill(128))).toBe(0)
    const quiet = levelOf(new Uint8Array(64).map((_, i) => (i % 2 ? 136 : 120)))
    const loud = levelOf(new Uint8Array(64).map((_, i) => (i % 2 ? 160 : 96)))
    expect(quiet).toBeGreaterThan(0)
    expect(loud).toBeGreaterThan(quiet)
    expect(levelOf(new Uint8Array(64).map((_, i) => (i % 2 ? 255 : 0)))).toBe(1)
  })

  it('reports the measured level of a playing reply and routes it on to the speakers', () => {
    vi.useFakeTimers()
    const connected: unknown[] = []
    const closed = vi.fn(async () => {})
    const analyser = {
      fftSize: 0,
      connect: () => {},
      disconnect: () => {},
      getByteTimeDomainData: (out: Uint8Array) => out.forEach((_, i) => (out[i] = i % 2 ? 160 : 96)),
    }
    const node = { connect: (d: unknown) => connected.push(d), disconnect: vi.fn() }
    const ctx: LevelContext = {
      createAnalyser: () => analyser,
      createMediaStreamSource: () => node,
      createMediaElementSource: () => node,
      destination: 'speakers',
      close: closed,
    }
    const levels: number[] = []
    const stop = watchLevel(document.createElement('audio'), (l) => levels.push(l), {
      audioContext: () => ctx,
      intervalMs: 50,
    })
    expect(connected).toEqual([analyser, 'speakers'])
    vi.advanceTimersByTime(120)
    expect(levels).toHaveLength(2)
    expect(levels[0]).toBeGreaterThan(0.5)
    stop()
    expect(levels.at(-1)).toBe(0)
    expect(closed).toHaveBeenCalled()
  })

  it('leaves the reply alone when the audio context is suspended', () => {
    const element = vi.fn()
    const ctx = {
      state: 'suspended',
      createMediaElementSource: element,
      close: vi.fn(async () => {}),
    } as unknown as LevelContext
    const levels: number[] = []
    watchLevel(document.createElement('audio'), (l) => levels.push(l), { audioContext: () => ctx })()
    expect(element).not.toHaveBeenCalled()
    expect(levels).toEqual([])
  })
})
