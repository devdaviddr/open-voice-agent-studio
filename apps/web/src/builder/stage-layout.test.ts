import { describe, expect, it } from 'vitest'
import { spreadForStage } from './stage-layout'

const at = (id: string, x: number, y: number, type = 'agent_step') => ({ id, type, position: { x, y } })

describe('stage layout (demo-stage T-8)', () => {
  it('leaves sticky notes off the stage (FR-19, AC-15)', () => {
    const out = spreadForStage([at('a', 0, 0), at('n', 40, 40, 'note')])
    expect(out.map((n) => n.id)).toEqual(['a'])
  })

  it('keeps room for an edge label between two columns of steps (FR-19, AC-15)', () => {
    const [a, b] = spreadForStage([at('a', 0, 0), at('b', 300, 0)])
    // A step is 240 wide; at least 200 of clear space remains for the label.
    expect(b.position.x - a.position.x).toBeGreaterThanOrEqual(440)
  })

  it('keeps steps in one row aligned, and rows apart (FR-19)', () => {
    const out = spreadForStage([at('a', 0, 0), at('b', 300, 10), at('c', 0, 120)])
    expect(Math.abs(out[1].position.y - out[0].position.y - 10)).toBeLessThan(0.001)
    expect(out[2].position.y - out[0].position.y).toBeGreaterThanOrEqual(240)
  })

  it('does not change the stored positions (FR-19)', () => {
    const input = [at('a', 0, 0), at('b', 300, 0)]
    spreadForStage(input)
    expect(input[1].position).toEqual({ x: 300, y: 0 })
  })
})
