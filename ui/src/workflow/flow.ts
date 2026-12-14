// Save / load / import / export of flow files.
//
// A flow is the canvas graph plus the little things that make it feel like
// *your* workspace: node positions, viewport, the appearance you chose, and the
// panel layout. The `graph` block is exactly the engine's own format, so a
// saved flow is also a workflow the CLI can run:
//
//   uv run nineshift run my_flow.nineshift.json
//
// That dual-purpose choice is deliberate - it avoids two formats drifting apart,
// and it means "save" costs nothing to implement on the engine side.
//
// Pure and React-free: unit-tested with `bun test`.

import type { Edge } from '@xyflow/react'
import type { NineShiftNode } from '../hooks/useWorkflow'
import { toEngineGraph } from './runGraph'

/** Bump when the on-disk shape changes in a way old readers cannot handle. */
export const FLOW_FORMAT = 1

export interface FlowMeta {
  name: string
  /** ISO timestamp of the last save; informational. */
  saved_at?: string
  /** Where this came from, for the "imported" vs "saved" distinction. */
  origin?: 'nineshift' | 'imported'
}

export interface FlowViewport {
  x: number
  y: number
  zoom: number
}

export interface FlowAppearance {
  theme?: 'dark' | 'light'
  palette?: string
}

export interface Flow {
  format: 'nineshift-flow'
  version: number
  name: string
  saved_at: string
  /** The engine-runnable graph: nodes `{id,type,params}` and edges. */
  graph: {
    nodes: { id: string; type: string; params: Record<string, unknown> }[]
    edges: { from: string; to: string; from_port: string; to_port: string }[]
  }
  /** Canvas layout, keyed by node id. Missing entries are laid out fresh. */
  layout: {
    nodes: Record<string, { x: number; y: number }>
    viewport?: FlowViewport
  }
  appearance?: FlowAppearance
}

export interface BuildFlowInput {
  name: string
  nodes: NineShiftNode[]
  edges: Edge[]
  viewport?: FlowViewport
  appearance?: FlowAppearance
}

/** Serialise the current canvas into a flow document. */
export function buildFlow(input: BuildFlowInput): Flow {
  const { name, nodes, edges, viewport, appearance } = input
  const layout: Flow['layout'] = { nodes: {} }
  for (const node of nodes) {
    layout.nodes[node.id] = { x: node.position.x, y: node.position.y }
  }
  if (viewport) layout.viewport = viewport

  return {
    format: 'nineshift-flow',
    version: FLOW_FORMAT,
    name,
    saved_at: new Date().toISOString(),
    graph: toEngineGraph(nodes, edges),
    layout,
    ...(appearance ? { appearance } : {}),
  }
}

/** Pretty-printed JSON, ready to write to disk or a clipboard. */
export function serializeFlow(flow: Flow): string {
  return JSON.stringify(flow, null, 2)
}

export type ParseResult =
  | { ok: true; flow: Flow }
  | { ok: false; reason: string }

/** Parse and validate a flow document.
 *
 * Validation is deliberately strict about the things that would otherwise fail
 * confusingly later (missing nodes, unknown node types are checked against the
 * catalog by the caller), and forgiving about optional blocks (an older file
 * with no `appearance` still loads). */
export function parseFlow(text: string): ParseResult {
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch (error) {
    return {
      ok: false,
      reason: `This file is not valid JSON. ${error instanceof Error ? error.message : ''}`.trim(),
    }
  }

  if (typeof raw !== 'object' || raw === null) {
    return { ok: false, reason: 'This file does not contain a flow.' }
  }
  const doc = raw as Record<string, unknown>

  // Accept the engine's own workflow files too, so a CLI-authored graph can be
  // opened without conversion. A flow normally nests its graph under
  // `graph`, but a graph may equally sit at the top level - fall back to the
  // document itself so a tagged file is never rejected for being "empty".
  const isFlow = doc.format === 'nineshift-flow'
  const nested = doc.graph
  const graph = (
    nested && typeof nested === 'object' ? nested : doc
  ) as Record<string, unknown>
  if (!graph || typeof graph !== 'object') {
    return { ok: false, reason: 'This file has no workflow in it.' }
  }

  const nodes = graph.nodes
  if (!Array.isArray(nodes) || nodes.length === 0) {
    return { ok: false, reason: 'The workflow has no nodes.' }
  }

  // Version check runs before anything else can mislead: a file written by a
  // newer 9Shift should say so, whatever shape its contents are in.
  if (isFlow) {
    const version = doc.version
    if (typeof version === 'number' && version > FLOW_FORMAT) {
      return {
        ok: false,
        reason: `This flow was saved by a newer version of 9Shift (format ${version}).`,
      }
    }
  }

  const ids = new Set<string>()
  for (const node of nodes) {
    if (typeof node !== 'object' || node === null) {
      return { ok: false, reason: 'One of the nodes is not readable.' }
    }
    const n = node as Record<string, unknown>
    if (typeof n.id !== 'string' || !n.id) {
      return { ok: false, reason: 'A node is missing its id.' }
    }
    if (ids.has(n.id)) {
      return { ok: false, reason: `Two nodes share the id "${n.id}".` }
    }
    ids.add(n.id)
    if (typeof n.type !== 'string' || !n.type) {
      return { ok: false, reason: `Node "${n.id}" has no type.` }
    }
  }

  // Validation above guarantees the fields a Flow needs, so the document
  // is only *narrowed* here. `doc` is Record<string, unknown> because it came
  // straight from JSON, hence the hop through `unknown`.
  const flow = (isFlow ? doc : { ...doc, format: 'nineshift-flow' }) as unknown as Flow
  return { ok: true, flow }
}

/** Nodes that reference a type the catalog does not know about.
 *
 * Returning these rather than dropping them matters: the user should be told
 * which nodes will not work, not silently lose part of their workflow. */
export function unknownNodeTypes(
  flow: Flow,
  knownTypes: Set<string>,
): { id: string; type: string }[] {
  return flow.graph.nodes
    .filter((node) => !knownTypes.has(node.type))
    .map((node) => ({ id: node.id, type: node.type }))
}

/** Edges that point at a node or port that does not exist, so a hand-edited or
 * partially-compatible file cannot produce dangling connections. */
export function danglingEdges(
  flow: Flow,
  nodePorts: Map<string, { inputs: string[]; outputs: string[] }>,
): { from: string; to: string; port: string }[] {
  const bad: { from: string; to: string; port: string }[] = []
  for (const edge of flow.graph.edges) {
    const source = nodePorts.get(edge.from)
    const target = nodePorts.get(edge.to)
    if (!source || !target) {
      bad.push({ from: edge.from, to: edge.to, port: 'missing node' })
      continue
    }
    if (!source.outputs.includes(edge.from_port)) {
      bad.push({ from: edge.from, to: edge.to, port: edge.from_port })
    } else if (!target.inputs.includes(edge.to_port)) {
      bad.push({ from: edge.from, to: edge.to, port: edge.to_port })
    }
  }
  return bad
}

/** A short, human filename for a flow name.
 *
 * Analysts name flows things like "MN Address Points - Q3 cleanup"; this
 * turns that into something safe on every filesystem while keeping it readable. */
/** Characters no mainstream filesystem accepts in a name. Control characters
 * are filtered separately below, since they cannot be written literally. */
const UNSAFE_NAME_CHARS = /[<>:"/\\|?*]/g
const CONTROL_CHARS = new RegExp(String.fromCharCode(0) + '-' + String.fromCharCode(0x1f), 'g')

export function safeFileName(name: string, fallback = 'flow'): string {
  const cleaned = name
    .trim()
    .replace(CONTROL_CHARS, '')
    .replace(UNSAFE_NAME_CHARS, '')
    .replace(/\s+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^[.-]+/, '')
    .replace(/[.-]+$/, '')
    .slice(0, 80)
  return cleaned || fallback
}

/** Like {@link safeFileName} but keeps `/` so a flow can save into a subfolder
 * of the flows folder. Each segment is sanitised on its own; traversal
 * segments (`..`) sanitise to nothing and drop out. */
export function safeFlowPath(name: string, fallback = 'flow'): string {
  const segments = name
    .replace(/\\/g, '/')
    .split('/')
    .map((segment) => safeFileName(segment, ''))
    .filter((segment) => segment !== '')
  return segments.length > 0 ? segments.join('/') : fallback
}
