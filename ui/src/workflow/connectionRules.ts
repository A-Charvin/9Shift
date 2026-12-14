// Pure connection-validation rules for the workflow graph.
//
// Kept free of React so the edge-case logic (self-loops, cycles, over-filled
// inputs, duplicates) is unit-testable with `bun test`. All types are imported
// type-only, so this module has no runtime dependency on React Flow.

import type { Edge } from '@xyflow/react'
import type { NineShiftNode } from '../hooks/useWorkflow'

export interface ConnectionCheck {
  ok: boolean
  reason?: string
}

/** Minimal shape shared by React Flow's Connection and Edge. */
export interface ConnectionLike {
  source: string
  target: string
  sourceHandle?: string | null
  targetHandle?: string | null
}

/** A node wired back into itself is never valid in a pipeline DAG. */
export function isSelfLoop(connection: ConnectionLike): boolean {
  return connection.source === connection.target
}

/** True if a path already exists target → … → source, so adding source→target
 * would close a directed cycle. Walks the existing edges (source → target). */
export function createsCycle(edges: Edge[], connection: ConnectionLike): boolean {
  const adj = new Map<string, string[]>()
  for (const e of edges) {
    const list = adj.get(e.source) ?? []
    list.push(e.target)
    adj.set(e.source, list)
  }
  const seen = new Set<string>()
  const stack: string[] = [connection.target]
  while (stack.length > 0) {
    const cur = stack.pop() as string
    if (cur === connection.source) return true
    if (seen.has(cur)) continue
    seen.add(cur)
    for (const next of adj.get(cur) ?? []) stack.push(next)
  }
  return false
}

/** Whether one input port (or any input, when the port is unknown) accepts
 * more than one connection. */
export function targetAcceptsMultiple(
  nodes: NineShiftNode[],
  targetId: string,
  targetHandle?: string | null,
): boolean {
  const node = nodes.find((n) => n.id === targetId)
  if (!node) return false
  if (targetHandle) {
    const port = node.data.inputs[targetHandle]
    if (port) return port.accepts_multiple
  }
  return Object.values(node.data.inputs).some((p) => p.accepts_multiple)
}

/** Full validity check for a proposed connection. */
export function validateConnection(
  connection: ConnectionLike,
  edges: Edge[],
  nodes: NineShiftNode[],
): ConnectionCheck {
  if (isSelfLoop(connection)) {
    return { ok: false, reason: 'A node cannot connect to itself.' }
  }

  const duplicate = edges.some(
    (e) =>
      e.source === connection.source &&
      e.target === connection.target &&
      (e.sourceHandle ?? null) === (connection.sourceHandle ?? null) &&
      (e.targetHandle ?? null) === (connection.targetHandle ?? null),
  )
  if (duplicate) {
    return { ok: false, reason: 'Those ports are already connected.' }
  }

  if (createsCycle(edges, connection)) {
    return { ok: false, reason: 'That connection would create a loop.' }
  }

  // Arity is per input port: a node with several single-use inputs (or one
  // fan-in input) must not be judged by all of its inputs together.
  const hasIncoming = edges.some(
    (e) =>
      e.target === connection.target &&
      (connection.targetHandle
        ? e.targetHandle === connection.targetHandle
        : true),
  )
  if (
    hasIncoming &&
    !targetAcceptsMultiple(nodes, connection.target, connection.targetHandle)
  ) {
    return { ok: false, reason: 'That input already has a connection.' }
  }

  return { ok: true }
}