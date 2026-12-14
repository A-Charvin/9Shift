// Auto-arrange: lay a workflow out in columns by dependency depth.
//
// Cards are ~200px wide and the canvas pane is often only ~780px across, so
// hand-placed graphs quickly overlap - and an overlapping card physically covers
// its neighbour's port handles, which silently swallows drag-to-connect. Rather
// than police placement, this arranges the whole graph into tidy columns: every
// node with no un-placed upstream dependency sits in the next column, so data
// always flows left to right and nothing overlaps.
//
// Pure and dependency-free so the arrangement rules are unit-tested. The
// convention is a simple longest-path layering (depth = 1 + max upstream depth),
// which is stable, predictable, and good enough for the pipelines this app
// builds. Crossing minimisation is deliberately out of scope.

import type { XYPosition } from '@xyflow/react'

export interface LayoutNode {
  id: string
  width?: number
  height?: number
}

export interface LayoutEdge {
  source: string
  target: string
}

export interface LayoutOptions {
  /** Card width used when a node does not carry its own measurement. */
  nodeWidth?: number
  /** Card height used when a node does not carry its own measurement. */
  nodeHeight?: number
  /** Horizontal gap between columns. */
  columnGap?: number
  /** Vertical gap between cards in the same column. */
  rowGap?: number
}

const DEFAULTS: Required<LayoutOptions> = {
  nodeWidth: 200,
  nodeHeight: 150,
  columnGap: 90,
  rowGap: 34,
}

/** Depth of each node: 0 for sources, else 1 + the deepest upstream depth.
 *
 * Edges that name a node not in `nodes` are ignored rather than throwing - a
 * half-loaded graph should still arrange. Cycles cannot reach here (the UI
 * refuses them), but a visited set keeps this total even if one somehow does. */
export function nodeDepths(nodes: LayoutNode[], edges: LayoutEdge[]): Map<string, number> {
  const ids = new Set(nodes.map((n) => n.id))
  const upstream = new Map<string, string[]>()
  for (const node of nodes) upstream.set(node.id, [])
  for (const edge of edges) {
    if (ids.has(edge.source) && ids.has(edge.target)) {
      upstream.get(edge.target)?.push(edge.source)
    }
  }

  const depths = new Map<string, number>()
  const visiting = new Set<string>()

  const depthOf = (id: string): number => {
    const known = depths.get(id)
    if (known !== undefined) return known
    // Guard against a malformed cyclic edge list: treat the back-edge as depth 0
    // rather than recursing forever.
    if (visiting.has(id)) return 0
    visiting.add(id)
    let depth = 0
    for (const parent of upstream.get(id) ?? []) {
      depth = Math.max(depth, depthOf(parent) + 1)
    }
    visiting.delete(id)
    depths.set(id, depth)
    return depth
  }

  for (const node of nodes) depthOf(node.id)
  return depths
}

export interface AutoLayoutResult {
  /** New top-left position per node id. */
  positions: Map<string, XYPosition>
  /** How many columns the arrangement used. */
  columns: number
}

/** Arrange `nodes` into left-to-right columns by dependency depth.
 *
 * Within a column, nodes keep their existing vertical order so a user's manual
 * tweaks are not scrambled more than necessary. Columns are vertically centred
 * on the tallest one, which keeps short branches from hanging off the top. */
export function autoLayout(
  nodes: LayoutNode[],
  edges: LayoutEdge[],
  options: LayoutOptions = {},
): AutoLayoutResult {
  const { nodeWidth, nodeHeight, columnGap, rowGap } = { ...DEFAULTS, ...options }
  const positions = new Map<string, XYPosition>()
  if (nodes.length === 0) return { positions, columns: 0 }

  const depths = nodeDepths(nodes, edges)

  // Group by depth, preserving the caller's order inside each column.
  const columns = new Map<number, LayoutNode[]>()
  for (const node of nodes) {
    const depth = depths.get(node.id) ?? 0
    const column = columns.get(depth)
    if (column) column.push(node)
    else columns.set(depth, [node])
  }

  const depthKeys = [...columns.keys()].sort((a, b) => a - b)

  // Measure each column so every one can be centred on the tallest.
  const heights = new Map<number, number>()
  for (const depth of depthKeys) {
    const column = columns.get(depth) ?? []
    const total =
      column.reduce((sum, n) => sum + (n.height ?? nodeHeight), 0) +
      rowGap * Math.max(0, column.length - 1)
    heights.set(depth, total)
  }
  const tallest = Math.max(...heights.values())

  depthKeys.forEach((depth, columnIndex) => {
    const column = columns.get(depth) ?? []
    const x = columnIndex * (nodeWidth + columnGap)
    const columnHeight = heights.get(depth) ?? 0
    let y = (tallest - columnHeight) / 2
    for (const node of column) {
      positions.set(node.id, { x, y })
      y += (node.height ?? nodeHeight) + rowGap
    }
  })

  return { positions, columns: depthKeys.length }
}