import { synthesize } from '@/api/tts'

export type Voice = { voice_id: string; speed: number }

// Everything the queue touches outside itself, so tests can supply fakes.
export type ReadAloudDeps = {
  synthesize: (text: string, voice: Voice) => Promise<Blob>
  createAudio: (url: string) => HTMLAudioElement
  createUrl: (blob: Blob) => string
  revokeUrl: (url: string) => void
}

export type ReadAloud = {
  /** Queue a reply; it plays after the ones before it. Does nothing when enabled() is false at play time. */
  speak: (text: string, voice: Voice) => void
  /** Pause what is playing and drop everything queued. */
  stop: () => void
  /** The element playing now, or null. */
  current: () => HTMLAudioElement | null
}

/** Read-aloud (MVP FR-19): replies are synthesised and played strictly one after another. */
export function createReadAloud(opts: {
  enabled: () => boolean
  onPlaying?: (playing: boolean, el: HTMLAudioElement | null) => void
  deps?: Partial<ReadAloudDeps>
}): ReadAloud {
  const runSynthesize = opts.deps?.synthesize ?? synthesize
  const createAudio = opts.deps?.createAudio ?? ((url: string) => new Audio(url))
  const createUrl = opts.deps?.createUrl ?? ((blob: Blob) => URL.createObjectURL(blob))
  const revokeUrl = opts.deps?.revokeUrl ?? ((url: string) => URL.revokeObjectURL(url))

  let queue = Promise.resolve()
  // Bumped by stop(): steps queued before it are dropped when they reach the front.
  let generation = 0
  let playing: HTMLAudioElement | null = null

  function speak(text: string, voice: Voice) {
    const gen = generation
    // Each step catches its own failure: a rejected or stuck promise would silence the queue.
    queue = queue.then(async () => {
      if (gen !== generation || !opts.enabled()) return
      let url = ''
      try {
        const clip = await runSynthesize(text, voice)
        if (gen !== generation) return // stopped while the reply was being synthesised
        url = createUrl(clip)
        const el = createAudio(url)
        playing = el
        const ended = new Promise<void>((done) => {
          el.onended = () => done()
          el.onpause = () => done()
          el.onerror = () => done()
        })
        opts.onPlaying?.(true, el)
        // A blocked autoplay rejects play() and never fires `ended`: skip instead of waiting.
        const started = await el.play().then(
          () => true,
          () => false,
        )
        if (started) await ended
      } catch {
        // TTS unreachable: the reply is still shown as text.
      } finally {
        opts.onPlaying?.(false, null)
        playing = null
        if (url) revokeUrl(url)
      }
    })
  }

  function stop() {
    generation += 1
    playing?.pause()
    queue = Promise.resolve()
  }

  function current() {
    return playing
  }

  return { speak, stop, current }
}
