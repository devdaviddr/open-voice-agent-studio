import type { CSSProperties } from 'react'
import { cn } from 'cn'
import { ORB_LABEL, orbScale, type OrbState } from './chat'

// One colour per state (live-chat FR-8); the gradients read on light and dark backgrounds.
const HUE: Record<OrbState, string> = {
  ready: 'from-slate-300 via-slate-400 to-slate-500 dark:from-slate-500 dark:via-slate-600 dark:to-slate-700',
  listening: 'from-sky-300 via-sky-500 to-indigo-500',
  thinking: 'from-violet-300 via-violet-500 to-fuchsia-500',
  speaking: 'from-fuchsia-400 via-violet-500 to-indigo-600',
}

/**
 * The chat view's avatar (live-chat FR-8–FR-10, FR-17, FR-18). The scale only applies under
 * motion-safe: with reduced motion the orb changes colour and nothing else.
 */
export function Orb({ state, level, size = 220 }: { state: OrbState; level: number; size?: number }) {
  const scale = orbScale(state, level)
  const vars = { '--orb-scale': scale, '--glow-scale': 1 + (scale - 1) * 2 } as CSSProperties
  return (
    <div
      role="img"
      aria-label={ORB_LABEL[state]}
      data-state={state}
      className="relative flex items-center justify-center"
      style={{ width: size, height: size, ...vars }}
    >
      <div
        className={cn(
          'absolute inset-0 rounded-full bg-gradient-to-br opacity-40 blur-2xl transition-[opacity,transform] duration-100',
          HUE[state],
          state === 'ready' && 'opacity-20',
          'motion-safe:[transform:scale(var(--glow-scale))]',
        )}
      />
      <div
        data-testid="orb-body"
        className={cn(
          'relative rounded-full bg-gradient-to-br shadow-2xl transition-[transform,background-color] duration-100',
          HUE[state],
          'motion-safe:[transform:scale(var(--orb-scale))]',
        )}
        style={{ width: size * 0.62, height: size * 0.62 }}
      >
        <div
          className={cn(
            'bg-background/30 absolute top-[18%] left-[22%] size-1/4 rounded-full blur-md',
            state === 'thinking' && 'motion-safe:animate-pulse',
          )}
        />
      </div>
    </div>
  )
}
