/**
 * Show an open assistant proposal on the canvas as ghosts (spec/builder-assistant FR-4).
 * Ghosts exist only in what is rendered; the draft in the store never contains them.
 */
import type { AgentSpec } from '@/gen/agent-spec'
import { specToFlow, type FlowEdge, type FlowNode } from './convert'

export type Ghosted = { nodes: FlowNode[]; edges: FlowEdge[] }

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

export function withGhosts(nodes: FlowNode[], edges: FlowEdge[], proposed: AgentSpec | null): Ghosted {
  if (!proposed) return { nodes, edges }
  const next = specToFlow(proposed)
  const nextNodes = new Map(next.nodes.map((n) => [n.id, n]))
  const nextEdges = new Map(next.edges.map((e) => [e.id, e]))
  const ids = new Set(nodes.map((n) => n.id))
  const edgeIds = new Set(edges.map((e) => e.id))

  const shownNodes: FlowNode[] = nodes.map((n) => {
    const after = nextNodes.get(n.id)
    if (!after) return { ...n, className: 'ovas-ghost-removed' }
    if (!same(after.data, n.data)) return { ...n, className: 'ovas-ghost-changed' }
    return n
  })
  for (const n of next.nodes)
    if (!ids.has(n.id))
      shownNodes.push({
        ...n,
        className: 'ovas-ghost-added',
        selectable: false,
        draggable: false,
        connectable: false,
        deletable: false,
      })

  const shownEdges: FlowEdge[] = edges.map((e) => {
    const after = nextEdges.get(e.id)
    if (!after) return { ...e, className: 'ovas-ghost-edge-removed' }
    if (!same(after.data, e.data)) return { ...e, className: 'ovas-ghost-edge-changed' }
    return e
  })
  for (const e of next.edges)
    if (!edgeIds.has(e.id))
      shownEdges.push({ ...e, className: 'ovas-ghost-edge-added', selectable: false, deletable: false })

  return { nodes: shownNodes, edges: shownEdges }
}
