// Unit tests for the workflow connection rules. Run with: bun test
// (Bun's built-in runner; no extra deps. Lives outside src/ so `tsc -b` and
// the production build never see it.)

import { describe, expect, test } from 'bun:test'
import type { Connection, Edge } from '@xyflow/react'
import {
  createsCycle,
  isSelfLoop,
  targetAcceptsMultiple,
  validateConnection,
} from '../src/workflow/connectionRules'
import type { NineShiftNode } from '../src/hooks/useWorkflow'

function node(id: string, inputs: string[] = [], multiple = false): NineShiftNode {
  const inputPorts = Object.fromEntries(
    inputs.map((name) => [
      name,
      { name, label: name, accepts_multiple: multiple, geometry: false },
    ]),
  )
  return {
    id,
    type: 'nineshift',
    position: { x: 0, y: 0 },
    data: { typeId: id, category: 'transform', label: id, inputs: inputPorts, outputs: {} },
  }
}

function conn(source: string, target: string): Connection {
  return { source, target, sourceHandle: 'out', targetHandle: 'in' }
}

function edge(source: string, target: string): Edge {
  return { id: `${source}-${target}`, source, target, sourceHandle: 'out', targetHandle: 'in' }
}

describe('isSelfLoop', () => {
  test('flags a node feeding itself', () => {
    expect(isSelfLoop(conn('A', 'A'))).toBe(true)
    expect(isSelfLoop(conn('A', 'B'))).toBe(false)
  })
})

describe('createsCycle', () => {
  test('direct back-edge closes a loop', () => {
    const edges = [edge('A', 'B')]
    expect(createsCycle(edges, conn('B', 'A'))).toBe(true)
  })

  test('indirect back-edge closes a loop', () => {
    const edges = [edge('A', 'B'), edge('B', 'C')]
    expect(createsCycle(edges, conn('C', 'A'))).toBe(true)
  })

  test('forward edge in a chain is fine', () => {
    const edges = [edge('A', 'B')]
    expect(createsCycle(edges, conn('B', 'C'))).toBe(false)
  })

  test('diamond does not create a loop', () => {
    const edges = [edge('A', 'B'), edge('A', 'C'), edge('B', 'D')]
    expect(createsCycle(edges, conn('C', 'D'))).toBe(false)
  })
})

describe('targetAcceptsMultiple', () => {
  test('reads the accepts_multiple flag', () => {
    const nodes = [node('join', ['left', 'right'], true), node('filter', ['rows'], false)]
    expect(targetAcceptsMultiple(nodes, 'join')).toBe(true)
    expect(targetAcceptsMultiple(nodes, 'filter')).toBe(false)
  })
})

describe('validateConnection', () => {
  test('rejects a self-loop', () => {
    const r = validateConnection(conn('A', 'A'), [], [node('A', ['x'])])
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/itself/i)
  })

  test('rejects a duplicate edge', () => {
    const edges = [edge('A', 'B')]
    const r = validateConnection(conn('A', 'B'), edges, [node('A'), node('B', ['x'])])
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/already connected/i)
  })

  test('rejects a cycle', () => {
    const edges = [edge('A', 'B'), edge('B', 'C')]
    const r = validateConnection(conn('C', 'A'), edges, [node('A', ['x']), node('B'), node('C')])
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/loop/i)
  })

  test('rejects a second input on a single-input node', () => {
    const edges = [edge('A', 'C')]
    const nodes = [node('A'), node('B'), node('C', ['x'], false)]
    const r = validateConnection(conn('B', 'C'), edges, nodes)
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/already has a connection/i)
  })

  test('allows a second input when the node accepts multiple', () => {
    const edges = [edge('A', 'C')]
    const nodes = [node('A'), node('B'), node('C', ['x'], true)]
    const r = validateConnection(conn('B', 'C'), edges, nodes)
    expect(r.ok).toBe(true)
  })

  test('accepts a fresh valid connection', () => {
    const r = validateConnection(conn('A', 'B'), [], [node('A'), node('B', ['x'])])
    expect(r.ok).toBe(true)
    expect(r.reason).toBeUndefined()
  })
})