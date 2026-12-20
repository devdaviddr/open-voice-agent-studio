import type { AudioContextLike } from '@/api/voice'

/**
 * The measured loudness of one audio source, 0..1, a few times a second (live-chat FR-9): the orb
 * grows with it. A reply's <audio> element is routed through the analyser and on to the speakers;
 * a microphone stream is only listened to.
 */
export type LevelContext = AudioContextLike & {
  createMediaElementSource: (el: HTMLMediaElement) => {
    connect: (dest: unknown) => void
    disconnect: () => void
  }
  destination: unknown
  state?: string
  close: () => Promise<void>
}

export type LevelOptions = { audioContext?: () => LevelContext; intervalMs?: number; gain?: number }

/** RMS of 8-bit time-domain samples, scaled so ordinary speech reaches the top. */
export function levelOf(samples: Uint8Array, gain = 4): number {
  if (!samples.length) return 0
  let sum = 0
  for (const s of samples) {
    const v = (s - 128) / 128
    sum += v * v
  }
  return Math.min(1, Math.sqrt(sum / samples.length) * gain)
}

export function watchLevel(
  source: MediaStream | HTMLMediaElement,
  onLevel: (level: number) => void,
  opts: LevelOptions = {},
): () => void {
  let ctx: LevelContext
  try {
    ctx = (opts.audioContext ?? (() => new AudioContext() as unknown as LevelContext))()
  } catch {
    return () => {} // no Web Audio: the orb keeps its state colour, at rest
  }
  // A context made before the page was interacted with starts suspended, and a reply routed
  // through it would play silent: leave the audio alone and the orb at rest.
  if (ctx.state === 'suspended') {
    void ctx.close().catch(() => {})
    return () => {}
  }
  const analyser = ctx.createAnalyser()
  analyser.fftSize = 512
  const element = source instanceof HTMLMediaElement ? source : null
  const node = element
    ? ctx.createMediaElementSource(element)
    : ctx.createMediaStreamSource(source as MediaStream)
  node.connect(analyser)
  if (element) node.connect(ctx.destination) // keep the reply audible
  const buffer = new Uint8Array(analyser.fftSize)
  const timer = window.setInterval(() => {
    analyser.getByteTimeDomainData(buffer)
    onLevel(levelOf(buffer, opts.gain))
  }, opts.intervalMs ?? 60)
  return () => {
    window.clearInterval(timer)
    node.disconnect()
    analyser.disconnect()
    void ctx.close().catch(() => {})
    onLevel(0)
  }
}
