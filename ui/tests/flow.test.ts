// Tests for flow save/load: serialization, parsing, and validation.
//
// The round-trip is the important one: what is saved must load back into the
// same graph, and a bad or foreign file must fail with a reason a person can
// act on rather than throwing.

import { describe, expect, test } from 'bun:test'
import type { Edge } from '@xyflow/react'
import type { NineShiftNode } from '../src/hooks/useWorkflow'
import {
  buildFlow,
  danglingEdges,
  parseFlow,
  safeFileName,
  safeFlowPath,
  serializeFlow,
  unknownNodeTypes,
  FLOW_FORMAT,
} from '../src/workflow/flow'

function node(id: string, typeId: string, params: Record<string, unknown>, x = 0, y = 0): NineShiftNode {
  return {
    id,
    type: 'nineshift',
    position: { x, y },
    style: { width: 200 },
    selected: false,
    data: {
      typeId,
      category: 'input',
      label: typeId,
      description: '',
      inputs: {},
      outputs: { out: { name: 'out', label: 'Out', accepts_multiple: false, geometry: false } },
      schema: {},
      params,
    },
  }
}

const nodes: NineShiftNode[] = [node('read_1', 'read.csv', { path: 'a.csv' }, 10, 20)]
const edges: Edge[] = []

describe('buildFlow', () => {
  const flow = buildFlow({ name: 'MN Points', nodes, edges })

  test('is tagged with the format and version', () => {
    expect(flow.format).toBe('nineshift-flow')
    expect(flow.version).toBe(FLOW_FORMAT)
  })

  test('carries the name and a timestamp', () => {
    expect(flow.name).toBe('MN Points')
    expect(Number.isNaN(Date.parse(flow.saved_at))).toBe(false)
  })

  test('emits an engine-runnable graph', () => {
    expect(flow.graph.nodes).toEqual([
      { id: 'read_1', type: 'read.csv', params: { path: 'a.csv' } },
    ])
    expect(flow.graph.edges).toEqual([])
  })

  test('records node positions so the canvas reopens the same', () => {
    expect(flow.layout.nodes).toEqual({ read_1: { x: 10, y: 20 } })
  })

  test('includes appearance when given', () => {
    const withLook = buildFlow({
      name: 'x',
      nodes,
      edges,
      appearance: { theme: 'light', palette: 'rose' },
    })
    expect(withLook.appearance).toEqual({ theme: 'light', palette: 'rose' })
  })

  test('omits appearance when not given', () => {
    expect(flow.appearance).toBeUndefined()
  })
})

describe('round trip', () => {
  test('a saved flow parses back to the same graph', () => {
    const parsed = parseFlow(serializeFlow(buildFlow({ name: 'N', nodes, edges })))
    expect(parsed.ok).toBe(true)
    if (!parsed.ok) return
    expect(parsed.flow.graph.nodes).toEqual([
      { id: 'read_1', type: 'read.csv', params: { path: 'a.csv' } },
    ])
    expect(parsed.flow.layout.nodes.read_1).toEqual({ x: 10, y: 20 })
    expect(parsed.flow.name).toBe('N')
  })

  test('edges survive the round trip', () => {
    const two = [
      node('read_1', 'read.csv', { path: 'a.csv' }),
      node('filter_1', 'row.filter', { expression: 'x > 1' }),
    ]
    const link: Edge[] = [
      {
        id: 'e1',
        source: 'read_1',
        target: 'filter_1',
        sourceHandle: 'out',
        targetHandle: 'in',
      },
    ]
    const parsed = parseFlow(serializeFlow(buildFlow({ name: 'N', nodes: two, edges: link })))
    expect(parsed.ok).toBe(true)
    if (!parsed.ok) return
    expect(parsed.flow.graph.edges).toEqual([
      { from: 'read_1', to: 'filter_1', from_port: 'out', to_port: 'in' },
    ])
  })
})

describe('parseFlow', () => {
  test('accepts a bare engine workflow (no flow wrapper)', () => {
    const parsed = parseFlow(
      JSON.stringify({ nodes: [{ id: 'a', type: 'read.csv', params: {} }], edges: [] }),
    )
    expect(parsed.ok).toBe(true)
  })

  test('rejects invalid JSON with a readable reason', () => {
    const parsed = parseFlow('{not json')
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.reason).toContain('not valid JSON')
  })

  test('rejects a file with no workflow in it', () => {
    // Anything without a nodes list is not a workflow.
    const parsed = parseFlow(JSON.stringify({ hello: 'world' }))
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.reason).toContain('no nodes')
  })

  test('rejects a workflow with no nodes', () => {
    const parsed = parseFlow(JSON.stringify({ nodes: [], edges: [] }))
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.reason).toContain('no nodes')
  })

  test('rejects a node without a type', () => {
    const parsed = parseFlow(JSON.stringify({ nodes: [{ id: 'a' }], edges: [] }))
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.reason).toContain('no type')
  })

  test('rejects duplicate node ids', () => {
    const parsed = parseFlow(
      JSON.stringify({
        nodes: [
          { id: 'a', type: 'read.csv' },
          { id: 'a', type: 'row.filter' },
        ],
        edges: [],
      }),
    )
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.reason).toContain('share the id')
  })

  test('refuses a flow saved by a newer version', () => {
    const parsed = parseFlow(
      JSON.stringify({
        format: 'nineshift-flow',
        version: FLOW_FORMAT + 5,
        nodes: [{ id: 'a', type: 'read.csv' }],
        edges: [],
      }),
    )
    expect(parsed.ok).toBe(false)
    if (!parsed.ok) expect(parsed.reason).toContain('newer version')
  })

  test('an older flow with no appearance still loads', () => {
    const parsed = parseFlow(
      JSON.stringify({
        format: 'nineshift-flow',
        version: 1,
        name: 'Old',
        saved_at: '2026-01-01T00:00:00.000Z',
        graph: { nodes: [{ id: 'a', type: 'read.csv', params: {} }], edges: [] },
        layout: { nodes: {} },
      }),
    )
    expect(parsed.ok).toBe(true)
  })

  test('a tagged flow with a top-level graph still loads', () => {
    // Regression: the graph used to be read only from `graph`, so a file tagged
    // as a flow but carrying its nodes at the top level was rejected.
    const parsed = parseFlow(
      JSON.stringify({
        format: 'nineshift-flow',
        version: 1,
        name: 'Flat',
        nodes: [{ id: 'a', type: 'read.csv', params: {} }],
        edges: [],
      }),
    )
    expect(parsed.ok).toBe(true)
  })
})

describe('unknownNodeTypes', () => {
  const flow = buildFlow({
    name: 'N',
    nodes: [node('a', 'read.csv', {}), node('b', 'write.mystery', {})],
    edges,
  })

  test('reports only the types the catalog does not have', () => {
    const unknown = unknownNodeTypes(flow, new Set(['read.csv']))
    expect(unknown).toEqual([{ id: 'b', type: 'write.mystery' }])
  })

  test('reports nothing when every type is known', () => {
    const unknown = unknownNodeTypes(flow, new Set(['read.csv', 'write.mystery']))
    expect(unknown).toEqual([])
  })
})

describe('danglingEdges', () => {
  test('flags an edge whose node is missing', () => {
    const flow = buildFlow({ name: 'N', nodes, edges: [] })
    flow.graph.edges = [{ from: 'read_1', to: 'ghost', from_port: 'out', to_port: 'in' }]
    const ports = new Map([['read_1', { inputs: [], outputs: ['out'] }]])
    const bad = danglingEdges(flow, ports)
    expect(bad).toHaveLength(1)
    expect(bad[0]?.port).toBe('missing node')
  })

  test('flags an edge naming a port the node does not have', () => {
    const flow = buildFlow({ name: 'N', nodes, edges: [] })
    flow.graph.edges = [{ from: 'read_1', to: 'read_1', from_port: 'nope', to_port: 'in' }]
    const ports = new Map([['read_1', { inputs: ['in'], outputs: ['out'] }]])
    const bad = danglingEdges(flow, ports)
    expect(bad).toHaveLength(1)
    expect(bad[0]?.port).toBe('nope')
  })

  test('accepts a well-formed edge', () => {
    const flow = buildFlow({ name: 'N', nodes, edges: [] })
    flow.graph.edges = [{ from: 'read_1', to: 'read_1', from_port: 'out', to_port: 'in' }]
    const ports = new Map([['read_1', { inputs: ['in'], outputs: ['out'] }]])
    expect(danglingEdges(flow, ports)).toEqual([])
  })
})

describe('safeFileName', () => {
  test('keeps a simple name', () => {
    expect(safeFileName('MN Address Points')).toBe('MN-Address-Points')
  })

  test('strips characters filesystems reject', () => {
    expect(safeFileName('a/b:c*d?e')).toBe('abcde')
  })

  test('collapses runs of separators', () => {
    expect(safeFileName('a   --   b')).toBe('a-b')
  })

  test('removes leading and trailing dots and dashes', () => {
    expect(safeFileName('...hidden-')).toBe('hidden')
  })

  test('falls back when nothing usable remains', () => {
    expect(safeFileName('///')).toBe('flow')
    expect(safeFileName('')).toBe('flow')
  })

  test('limits the length', () => {
    expect(safeFileName('x'.repeat(200))).toHaveLength(80)
  })
})

describe('safeFlowPath', () => {
  test('keeps a subfolder, sanitising each segment', () => {
    expect(safeFlowPath('projects/my flow')).toBe('projects/my-flow')
  })

  test('treats backslashes as separators too', () => {
    expect(safeFlowPath('projects\\sub\\x')).toBe('projects/sub/x')
  })

  test('drops traversal and empty segments', () => {
    expect(safeFlowPath('../evil//name/')).toBe('evil/name')
    expect(safeFlowPath('./a/./b')).toBe('a/b')
  })

  test('falls back when nothing usable remains', () => {
    expect(safeFlowPath('')).toBe('flow')
    expect(safeFlowPath('../..')).toBe('flow')
    expect(safeFlowPath('', 'Untitled')).toBe('Untitled')
  })
})