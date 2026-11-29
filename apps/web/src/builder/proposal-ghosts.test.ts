import { describe, expect, it } from 'vitest'
import type { AgentSpec } from '@/gen/agent-spec'
import { specToFlow } from './convert'
import { withGhosts } from './proposal-ghosts'

const base = {
  schema_version: '1',
  settings: {},
  variables: [],
  knowledge: [],
  tools: [],
  graph: {
    nodes: [
      { id: 'start', type: 'start', position: { x: 0, y: 0 }, data: { first_message: null, set: {} } },
      { id: 'main', type: 'agent_step', position: { x: 300, y: 0 }, data: { label: 'Main', prompt: '' } },
      { id: 'old', type: 'agent_step', position: { x: 300, y: 200 }, data: { label: 'Old', prompt: '' } },
    ],
    edges: [{ id: 'e1', source: 'start', target: 'main', order: 1, condition: null }],
  },
} as unknown as AgentSpec

describe('withGhosts', () => {
  it('marks added, changed and removed parts without touching the draft', () => {
    // builder-assistant AC-3
    const { nodes, edges } = specToFlow(base)
    const proposed = structuredClone(base)
    proposed.graph.nodes[1].data = { label: 'Main', prompt: 'Help.' } as never
    proposed.graph.nodes = proposed.graph.nodes.filter((n) => n.id !== 'old')
    proposed.graph.nodes.push({
      id: 'ast-new',
      type: 'agent_step',
      position: { x: 620, y: 0 },
      data: { label: 'New', prompt: '' },
    } as never)
    proposed.graph.edges.push({ id: 'e2', source: 'main', target: 'ast-new', order: 1, condition: null })

    const shown = withGhosts(nodes, edges, proposed)
    const cls = Object.fromEntries(shown.nodes.map((n) => [n.id, n.className]))
    expect(cls).toEqual({
      start: undefined,
      main: 'ovas-ghost-changed',
      old: 'ovas-ghost-removed',
      'ast-new': 'ovas-ghost-added',
    })
    const added = shown.nodes.find((n) => n.id === 'ast-new')!
    expect([added.draggable, added.selectable]).toEqual([false, false])
    expect(shown.edges.map((e) => [e.id, e.className])).toEqual([
      ['e1', undefined],
      ['e2', 'ovas-ghost-edge-added'],
    ])
    expect(nodes.every((n) => n.className === undefined)).toBe(true)
  })

  it('shows the draft as it is without a proposal', () => {
    const { nodes, edges } = specToFlow(base)
    expect(withGhosts(nodes, edges, null)).toEqual({ nodes, edges })
  })
})
