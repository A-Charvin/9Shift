// Turn the canvas graph into the engine's wire format, and refuse to run an
// obviously incomplete workflow with a plain-language reason.
//
// The engine accepts `{id, type, params}` nodes and `{from, to, from_port,
// to_port}` edges. React Flow stores handles separately, so this module is the
// one place that maps a handle id onto an engine port. Ports are now rendered
// per name (a filter's `passed`/`failed`), so the ids line up exactly.
//
// Pure and React-free: unit-tested with `bun test`.

import type { Edge } from '@xyflow/react'
import type { NineShiftNode } from '../hooks/useWorkflow'
import { asSchema } from './params'

export interface EngineNode {
  id: string
  type: string
  params: Record<string, unknown>
}

export interface EngineEdge {
  from: string
  to: string
  from_port: string
  to_port: string
}

export interface EngineGraph {
  nodes: EngineNode[]
  edges: EngineEdge[]
  params: Record<string, unknown>
}

export interface RunCheck {
  ok: boolean
  reason?: string
  /** The node to select so the user can see what needs fixing. */
  nodeId?: string
}

const PARAM_LABELS: Record<string, string> = {
  path: 'file',
  name: 'field name',
  expression: 'expression',
  type: 'field type',
  delimiter: 'delimiter',
}

function isBlank(value: unknown): boolean {
  if (value === undefined || value === null) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  return false
}

/** Required params that are missing or blank, in schema order. */
export function missingRequiredParams(node: NineShiftNode): string[] {
  const schema = asSchema(node.data.schema)
  const params = node.data.params
  return (schema.required ?? []).filter((key) => isBlank(params[key]))
}

/** Validate a graph before submitting it. Returns the first actionable problem. */
export function validateRunGraph(nodes: NineShiftNode[], edges: Edge[]): RunCheck {
  if (nodes.length === 0) {
    return { ok: false, reason: 'Add at least one node before running.' }
  }

  for (const node of nodes) {
    const inputCount = Object.keys(node.data.inputs).length
    if (inputCount > 0 && !edges.some((edge) => edge.target === node.id)) {
      return {
        ok: false,
        nodeId: node.id,
        reason: `${node.data.label} needs an input connection. Connect a node to it first.`,
      }
    }

    const missing = missingRequiredParams(node)
    if (missing.length > 0) {
      const label = PARAM_LABELS[missing[0]] ?? missing[0]
      return {
        ok: false,
        nodeId: node.id,
        reason: `${node.data.label} needs its ${label}. Select it to fill this in.`,
      }
    }
  }

  return { ok: true }
}

/** Drop keys the engine should see as unset, so an emptied *optional* field does
 * not become an invalid empty string. False and 0 are real values, so keep them.
 *
 * A **required** key is always kept, even when empty: the engine's schema check
 * reports a missing required property, so dropping it turns "fill this in" into
 * a confusing "'name' is a required property" error. Keeping it lets the node's
 * own validation produce the fixable hint instead. */
export function cleanParams(
  params: Record<string, unknown>,
  required: readonly string[] = [],
): Record<string, unknown> {
  const requiredSet = new Set(required)
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue
    if (typeof value === 'string' && value.trim() === '' && !requiredSet.has(key)) continue
    if (Array.isArray(value) && value.length === 0 && !requiredSet.has(key)) continue
    out[key] = value
  }
  return out
}

function firstPort(node: NineShiftNode | undefined, direction: 'in' | 'out'): string | undefined {
  if (!node) return undefined
  const ports = direction === 'in' ? node.data.inputs : node.data.outputs
  return Object.keys(ports)[0]
}

/**
 * True for a drive path (`C:\...` or `C:/...`), a rooted path, or a UNC path.
 * Used only to decide whether a writer path typed by the user is already the
 * full destination, or a bare name to save under the flow outputs folder.
 */
export function isAbsoluteUiPath(path: string): boolean {
  return (
    /^[a-zA-Z][a-zA-Z0-9]*:/.test(path) ||
    path.startsWith('/') ||
    path.startsWith('\\\\')
  )
}

/** Join a directory and a file name with whichever separator the dir uses. */
export function joinUiPath(dir: string, name: string): string {
  if (dir.endsWith('/') || dir.endsWith('\\')) return dir + name
  const sep = dir.includes('\\') ? '\\' : '/'
  return dir + sep + name
}

/** Append the writer's default ending when the name has none (engine parity). */
export function withDefaultExtension(
  path: string,
  extensions: string[] | undefined,
): string {
  if (!extensions || extensions.length === 0) return path
  const base = path.split(/[\\/]/).pop() ?? path
  if (base.includes('.')) return path
  return path + extensions[0]
}

/**
 * The accepted ending a file name actually carries (longest match wins, so
 * `flow.nineshift.json` matches `.nineshift.json`, not just `.json`), or '' when
 * the name carries none of the accepted endings.
 */
export function matchingExtension(
  name: string,
  extensions: string[] | undefined,
): string {
  if (!extensions || extensions.length === 0) return ''
  const lower = name.toLowerCase()
  let best = ''
  for (const ext of extensions) {
    if (lower.endsWith(ext.toLowerCase()) && ext.length > best.length) best = ext
  }
  return best
}

/**
 * Store writer outputs portably in a saved flow: an absolute path inside this
 * flow's outputs folder becomes the bare relative remainder
 * (`.../Outputs/my-flow/sub/out.csv` -> `sub/out.csv`), which resolves back
 * into the same folder at run time on any machine. Paths elsewhere, relative
 * paths, variable paths, and non-writer nodes are untouched (returned by
 * identity); separator and case differences are tolerated on the prefix.
 */
export function relativizeWriterPaths(
  nodes: NineShiftNode[],
  outputsDir: string | null,
): NineShiftNode[] {
  if (!outputsDir) return nodes
  const dir = outputsDir.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
  if (!dir) return nodes
  return nodes.map((node) => {
    if (!node.data.typeId.startsWith('write.')) return node
    const path = node.data.params.path
    if (typeof path !== 'string' || path.includes('${')) return node
    const normalized = path.replace(/\\/g, '/')
    if (!normalized.toLowerCase().startsWith(dir + '/')) return node
    const rel = normalized.slice(dir.length + 1)
    if (!rel) return node
    return { ...node, data: { ...node.data, params: { ...node.data.params, path: rel } } }
  })
}

/**
 * Point bare relative writer outputs at ${output_dir}, the per-flow outputs
 * folder the backend defaults (see POST /run). Absolute paths and paths that
 * already use a variable are left alone, as are reader inputs. Saved flow
 * files keep the path as typed -- this runs only on the wire graph.
 */
export function resolveRelativeOutputs(graph: EngineGraph, flowName: string): EngineGraph {
  const params = { ...graph.params, flow_name: flowName }
  const nodes = graph.nodes.map((node) => {
    if (!node.type.startsWith('write.')) return node
    const path = node.params.path
    if (typeof path !== 'string' || path.trim() === '') return node
    if (path.includes('${') || isAbsoluteUiPath(path)) return node
    return { ...node, params: { ...node.params, path: '${output_dir}/' + path } }
  })
  return { ...graph, nodes, params }
}

/**
 * A sensible default file stem for a writer: the nearest upstream reader's
 * file stem plus `_out` (`people.csv` -> `people_out`), or just `output`.
 * Walked upstream breadth-first so the closest reader wins.
 */
export function suggestedOutputStem(
  nodes: NineShiftNode[],
  edges: Edge[],
  nodeId: string,
): string {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const incoming = new Map<string, string[]>()
  for (const edge of edges) {
    const list = incoming.get(edge.target) ?? []
    list.push(edge.source)
    incoming.set(edge.target, list)
  }
  const seen = new Set<string>([nodeId])
  const queue: string[] = [nodeId]
  while (queue.length > 0) {
    const current = queue.shift() as string
    for (const upstreamId of incoming.get(current) ?? []) {
      if (seen.has(upstreamId)) continue
      seen.add(upstreamId)
      queue.push(upstreamId)
      const upstream = byId.get(upstreamId)
      if (!upstream || !upstream.data.typeId.startsWith('read.')) continue
      const path = upstream.data.params.path
      if (typeof path !== 'string' || path.trim() === '') continue
      const base = path.split(/[\\/]/).pop() ?? ''
      const dot = base.lastIndexOf('.')
      const stem = (dot > 0 ? base.slice(0, dot) : base)
        .replace(/[^a-zA-Z0-9-_]+/g, '-')
        .replace(/^-+|-+$/g, '')
      return stem ? `${stem}_out` : 'output'
    }
  }
  return 'output'
}

export function toEngineGraph(nodes: NineShiftNode[], edges: Edge[]): EngineGraph {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  return {
    nodes: nodes.map((node) => ({
      id: node.id,
      type: node.data.typeId,
      params: cleanParams(node.data.params, asSchema(node.data.schema).required ?? []),
    })),
    edges: edges.map((edge) => ({
      from: edge.source,
      to: edge.target,
      from_port:
        edge.sourceHandle ?? firstPort(byId.get(edge.source), 'out') ?? 'out',
      to_port: edge.targetHandle ?? firstPort(byId.get(edge.target), 'in') ?? 'in',
    })),
    params: {},
  }
}
