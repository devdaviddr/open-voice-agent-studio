import { describe, expect, it, vi } from 'vitest'
import { createReadAloud, type Voice } from './read-aloud'

type FakeAudio = {
  url: string
  play: ReturnType<typeof vi.fn>
  pause: ReturnType<typeof vi.fn>
  onended?: () => void
  onpause?: () => void
  onerror?: () => void
}

const voice: Voice = { voice_id: 'af_bella', speed: 1 }

type Fakes = {
  synthesize?: (text: string, voice: Voice) => Promise<Blob>
  play?: () => Promise<void>
}

function makeFakes(overrides: Fakes = {}) {
  const played: FakeAudio[] = []
  const revoked: string[] = []
  let nextUrl = 0
  return {
    played,
    revoked,
    synthesize: overrides.synthesize ?? vi.fn(async (text: string) => new Blob([text])),
    createAudio: vi.fn((url: string) => {
      const el: FakeAudio = {
        url,
        play: overrides.play ?? vi.fn(() => Promise.resolve()),
        pause: vi.fn(),
      }
      played.push(el)
      return el as unknown as HTMLAudioElement
    }),
    createUrl: vi.fn(() => `url-${nextUrl++}`),
    revokeUrl: vi.fn((url: string) => {
      revoked.push(url)
    }),
  }
}

// The queue is promise-based, so let every microtask settle between assertions.
async function flush(times = 3) {
  for (let i = 0; i < times; i++) await new Promise((r) => setTimeout(r, 0))
}

describe('createReadAloud', () => {
  it('plays queued replies one after another, in speak order', async () => {
    const fakes = makeFakes()
    const readAloud = createReadAloud({ enabled: () => true, deps: fakes })
    readAloud.speak('first', voice)
    readAloud.speak('second', voice)
    await flush()
    // The second reply waits for the first to finish.
    expect(fakes.createAudio.mock.calls.length).toBe(1)
    expect(readAloud.current()).toBe(fakes.played[0])
    fakes.played[0].onended?.()
    await flush()
    expect(fakes.createAudio.mock.calls.length).toBe(2)
    expect(fakes.played[1].url).toBe('url-1')
    fakes.played[1].onended?.()
    await flush()
    expect(readAloud.current()).toBe(null)
  })

  it('does nothing when read-aloud is off at play time', async () => {
    const fakes = makeFakes()
    const readAloud = createReadAloud({ enabled: () => false, deps: fakes })
    readAloud.speak('first', voice)
    await flush()
    expect(fakes.synthesize).not.toHaveBeenCalled()
    expect(fakes.createAudio).not.toHaveBeenCalled()
  })

  it('keeps playing the queue when a synthesis fails', async () => {
    const fakes = makeFakes({
      synthesize: vi.fn(async (text: string) => {
        if (text === 'first') throw new Error('Kokoro unreachable')
        return new Blob([text])
      }),
    })
    const readAloud = createReadAloud({ enabled: () => true, deps: fakes })
    readAloud.speak('first', voice)
    readAloud.speak('second', voice)
    await flush()
    expect(fakes.synthesize.mock.calls.length).toBe(2)
    expect(fakes.createAudio.mock.calls.length).toBe(1)
    fakes.played[0].onended?.()
    await flush()
    expect(readAloud.current()).toBe(null)
  })

  it('does not block the queue when autoplay is blocked', async () => {
    const fakes = makeFakes({ play: vi.fn(() => Promise.reject(new Error('autoplay blocked'))) })
    const readAloud = createReadAloud({ enabled: () => true, deps: fakes })
    readAloud.speak('first', voice)
    readAloud.speak('second', voice)
    await flush()
    // Without the play() fallback the first step would never resolve and the second stay queued.
    expect(fakes.createAudio.mock.calls.length).toBe(2)
    expect(fakes.revoked).toEqual(['url-0', 'url-1'])
  })

  it('stop() pauses the playing reply and drops what is queued', async () => {
    const fakes = makeFakes()
    const readAloud = createReadAloud({ enabled: () => true, deps: fakes })
    readAloud.speak('first', voice)
    readAloud.speak('second', voice)
    await flush()
    readAloud.stop()
    expect(fakes.played[0].pause).toHaveBeenCalled()
    fakes.played[0].onpause?.()
    await flush()
    expect(fakes.synthesize.mock.calls.length).toBe(1)
    expect(fakes.createAudio.mock.calls.length).toBe(1)
    expect(readAloud.current()).toBe(null)
  })

  it('does not play a reply whose synthesis finishes after stop()', async () => {
    let finish: (b: Blob) => void = () => {}
    const fakes = makeFakes({ synthesize: vi.fn(() => new Promise<Blob>((r) => (finish = r))) })
    const readAloud = createReadAloud({ enabled: () => true, deps: fakes })
    readAloud.speak('slow', voice)
    await flush()
    readAloud.stop()
    finish(new Blob(['slow']))
    await flush()
    expect(fakes.createAudio).not.toHaveBeenCalled()
  })

  it('reports playing state and revokes the blob url', async () => {
    const fakes = makeFakes()
    const onPlaying = vi.fn()
    const readAloud = createReadAloud({ enabled: () => true, onPlaying, deps: fakes })
    readAloud.speak('first', voice)
    await flush()
    expect(onPlaying.mock.calls[0]).toEqual([true, fakes.played[0]])
    fakes.played[0].onended?.()
    await flush()
    expect(onPlaying.mock.calls[1]).toEqual([false, null])
    expect(fakes.revokeUrl.mock.calls[0][0]).toBe('url-0')
  })
})
