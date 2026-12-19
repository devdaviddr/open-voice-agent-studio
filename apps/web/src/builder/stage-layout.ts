/**
 * The flow layout's own spacing (demo-stage FR-12): the builder's canvas is laid out for editing,
 * with sticky notes and steps close together. On the stage the same graph is shown spread out, so
 * an edge's label sits in clear space between two steps and nothing is cut off. Only what is drawn
 * moves; the agent's stored positions never change.
 */

type Placed = { id: string; type?: string; position: { x: number; y: number } }

/** A step's width on the canvas (`w-60`), and the clear run an edge label needs beside it. */
const NODE_W = 240
const LABEL_W = 200
/** Steps are about this tall; rows get this much clear height for the edge between them. */
const NODE_H = 150
const ROW_GAP = 90

/** Positions closer than this on an axis count as one column or row. */
const COLUMN_TOL = 140
const ROW_TOL = 70

/** Notes are the builder's own annotations; the stage shows the call, not the draft's margins. */
export const isNote = (n: { type?: string }) => n.type === 'note'

/**
 * Moves the groups of values on one axis apart: each gap grows by `grow`, and never falls below
 * `minGap`. Values keep their order and their offsets within a group.
 */
function spreadAxis(values: number[], tol: number, minGap: number, grow: number): (v: number) => number {
  const sorted = [...new Set(values)].sort((a, b) => a - b)
  const groups: number[][] = []
  for (const v of sorted) {
    const g = groups.at(-1)
    if (g && v - g[0] <= tol) g.push(v)
    else groups.push([v])
  }
  const centre = groups.map((g) => g.reduce((a, b) => a + b, 0) / g.length)
  const placed: number[] = []
  centre.forEach((c, i) => {
    placed.push(i === 0 ? c : placed[i - 1] + Math.max((c - centre[i - 1]) * grow, minGap))
  })
  return (v) => {
    const i = groups.findIndex((g) => g.includes(v))
    return placed[i] + (v - centre[i])
  }
}

/** The graph's steps for the stage: notes left out, columns and rows spread apart. */
export function spreadForStage<N extends Placed>(nodes: N[]): N[] {
  const steps = nodes.filter((n) => !isNote(n))
  if (steps.length === 0) return steps
  const x = spreadAxis(
    steps.map((n) => n.position.x),
    COLUMN_TOL,
    NODE_W + LABEL_W,
    1.25,
  )
  const y = spreadAxis(
    steps.map((n) => n.position.y),
    ROW_TOL,
    NODE_H + ROW_GAP,
    1.25,
  )
  return steps.map((n) => ({ ...n, position: { x: x(n.position.x), y: y(n.position.y) } }))
}
