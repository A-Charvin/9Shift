// Pure presentation helpers for the verbose run log and results table.
//
// The engine reports one record per node: status (`ran` / `cached` / `failed` /
// `not_run`), rows per output port, and a duration. These helpers turn that into
// plain-language labels a non-technical user can scan, and derive a summary if
// the backend did not send one. Unit-tested with `bun test`.

import type {
  JobPhase,
  PreviewRowsResponse,
  RunNodeJson,
  RunSummaryJson,
} from '../api'

export type { JobPhase, PreviewRowsResponse, RunNodeJson, RunSummaryJson }

export type RunNodeStatus = RunNodeJson['status']

export interface RunSelection {
  nodeId: string
  port: string
}

/** Human duration: "<1 ms", "412 ms", "1.24 s". */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return '-'
  if (ms < 1) return '<1 ms'
  if (ms < 1000) return `${Math.round(ms)} ms`
  const seconds = ms / 1000
  return `${seconds.toFixed(seconds < 10 ? 2 : 1)} s`
}

export function formatCount(n: number): string {
  return Math.max(0, Math.round(n)).toLocaleString('en-US')
}

/** Row count across every output port of one node. */
export function totalRows(rows: Record<string, number>): number {
  return Object.values(rows).reduce((sum, n) => sum + (Number.isFinite(n) ? n : 0), 0)
}

/** "10 rows" - or "passed 7 · failed 3" when a node has multiple ports. */
export function rowsLabel(rows: Record<string, number>): string {
  const entries = Object.entries(rows)
  if (entries.length === 0) return 'No output'
  if (entries.length === 1) {
    const count = entries[0][1]
    return `${formatCount(count)} row${count === 1 ? '' : 's'}`
  }
  return entries.map(([port, count]) => `${port} ${formatCount(count)}`).join(' · ')
}

export function statusLabel(status: RunNodeStatus): string {
  switch (status) {
    case 'ran':
      return 'Ran'
    case 'cached':
      return 'Cached'
    case 'failed':
      return 'Failed'
    case 'not_run':
      return 'Not run'
  }
}

/** Tone used by status dots/pills, mapped to CSS by the component. */
export type StatusTone = 'success' | 'muted' | 'danger' | 'warning'

export function statusTone(status: RunNodeStatus): StatusTone {
  switch (status) {
    case 'ran':
      return 'success'
    case 'cached':
      return 'muted'
    case 'failed':
      return 'danger'
    case 'not_run':
      return 'warning'
  }
}

/** Derive a summary when the backend omitted one (keeps the two in sync). */
export function summarize(nodes: RunNodeJson[], totalMs = 0): RunSummaryJson {
  const summary: RunSummaryJson = { ran: 0, cached: 0, failed: 0, not_run: 0, total_ms: totalMs }
  for (const node of nodes) {
    summary[node.status] += 1
  }
  return summary
}

/** A short, friendly headline for the run header. */
export function runHeadline(
  status: JobPhase | 'idle',
  summary: RunSummaryJson | null,
): string {
  if (status === 'idle') return 'No runs yet'
  if (status === 'pending' || status === 'running') return 'Running…'
  if (!summary) return status === 'success' ? 'Finished' : 'Stopped'

  const failed = summary.failed
  if (failed > 0) {
    const tail = summary.not_run > 0 ? ` · ${summary.not_run} not run` : ''
    return `${failed} node${failed === 1 ? '' : 's'} failed${tail}`
  }
  if (summary.ran === 0 && summary.cached > 0) {
    return `All ${summary.cached} node${summary.cached === 1 ? '' : 's'} cached in ${formatDuration(summary.total_ms)}`
  }
  const cached = summary.cached > 0 ? ` · ${summary.cached} cached` : ''
  return `${summary.ran} ran${cached} in ${formatDuration(summary.total_ms)}`
}

/** The node/port the results preview should open to by default: the last node
 * that produced rows (normally the sink), else the last node in the log. */
export function defaultSelection(nodes: RunNodeJson[]): RunSelection | null {
  for (let i = nodes.length - 1; i >= 0; i -= 1) {
    const node = nodes[i]
    const port = Object.keys(node.rows)[0]
    if ((node.status === 'ran' || node.status === 'cached') && port) {
      return { nodeId: node.node_id, port }
    }
  }
  const last = nodes[nodes.length - 1]
  if (!last) return null
  const port = Object.keys(last.rows)[0]
  return port ? { nodeId: last.node_id, port } : null
}

/** Format one cell of a preview table for display.
 *
 * `type` is the engine's Arrow column type. Geometry arrives as raw WKB bytes,
 * which is meaningless in a results table, so binary columns read as
 * "Geometry" instead of a byte count. */
export function formatCell(value: unknown, type?: string): string {
  if (value === null || value === undefined) return '-'
  if (type === 'binary') return 'Geometry'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return '-'
    return Number.isInteger(value) ? String(value) : value.toFixed(3).replace(/\.?0+$/, '')
  }
  if (typeof value === 'string') {
    if (value.trim() === '') return '-'
    if (value.length > 160) return `${value.slice(0, 157)}…`
    return value
  }
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

/** "First 50 of 1,204 rows" vs "10 rows". */
export function previewCaption(preview: PreviewRowsResponse | null): string {
  if (!preview) return ''
  const total = formatCount(preview.total_rows)
  if (preview.truncated) return `First ${formatCount(preview.rows.length)} of ${total} rows`
  return `${total} row${preview.total_rows === 1 ? '' : 's'}`
}
