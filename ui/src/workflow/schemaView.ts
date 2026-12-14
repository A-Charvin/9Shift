// Pure presentation helpers for live schema propagation.
//
// The engine returns, for every node port it could infer, a JSON Schema-ish
// blob: `{fields: [{name, type, nullable, crs}], geometry_field, crs}`. It also
// returns per-node errors carrying a `hint` ("Did you mean STATE?").
//
// Everything here is plain data-in / data-out so it can be unit-tested with
// `bun test` and so the React components stay thin. Nothing in this file knows
// about React or the DOM.

import type {
  CrsJson,
  PropagateResponse,
  SchemaErrorJson,
  SchemaFieldJson,
  SchemaJson,
} from '../api'

export type { SchemaErrorJson, SchemaFieldJson, SchemaJson }

/** An empty response, used before the first propagation completes. */
export const EMPTY_PROPAGATION: PropagateResponse = { schemas: {}, errors: {} }

// ---- Field type labels ---------------------------------------------------
//
// The engine speaks DuckDB physical types; a municipal GIS analyst does not.
// Map them to short, familiar words while keeping the raw type in a tooltip.

const TYPE_LABELS: Record<string, string> = {
  integer: 'Integer',
  bigint: 'Integer',
  double: 'Number',
  boolean: 'Yes/No',
  varchar: 'Text',
  date: 'Date',
  timestamp: 'Date & time',
  geometry: 'Geometry',
}

export function typeLabel(type: string | undefined): string {
  if (!type) return ''
  return TYPE_LABELS[type] ?? type
}

/** A short CRS label for badges: "EPSG:4326", "WKT", or ''. */
export function crsLabel(crs: CrsJson | null | undefined): string {
  if (!crs) return ''
  if (typeof crs.epsg === 'number') return `EPSG:${crs.epsg}`
  if (crs.wkt) return 'Custom CRS'
  return ''
}

// ---- Reading one node's outcome -----------------------------------------

/** All fields produced by a node, across every output port it inferred. */
export function fieldsForNode(
  propagation: PropagateResponse,
  nodeId: string,
): SchemaFieldJson[] {
  const fields: SchemaFieldJson[] = []
  for (const [key, schema] of Object.entries(propagation.schemas)) {
    const sep = key.lastIndexOf(':')
    const owner = sep === -1 ? key : key.slice(0, sep)
    if (owner !== nodeId) continue
    fields.push(...(schema.fields ?? []))
  }
  return fields
}

/** The output schema of one specific port, if the engine inferred it. */
export function schemaForPort(
  propagation: PropagateResponse,
  nodeId: string,
  port: string,
): SchemaJson | null {
  return propagation.schemas[`${nodeId}:${port}`] ?? null
}

/** The geometry field name a node produces, if any. */
export function geometryFieldFor(
  propagation: PropagateResponse,
  nodeId: string,
): string | null {
  for (const [key, schema] of Object.entries(propagation.schemas)) {
    const sep = key.lastIndexOf(':')
    const owner = sep === -1 ? key : key.slice(0, sep)
    if (owner !== nodeId) continue
    if (schema.geometry_field) return schema.geometry_field
  }
  return null
}

/** The CRS a node produces, formatted for a badge, or ''. */
export function crsForNode(propagation: PropagateResponse, nodeId: string): string {
  for (const [key, schema] of Object.entries(propagation.schemas)) {
    const sep = key.lastIndexOf(':')
    const owner = sep === -1 ? key : key.slice(0, sep)
    if (owner !== nodeId) continue
    const label = crsLabel(schema.crs)
    if (label) return label
  }
  return ''
}

// ---- Errors --------------------------------------------------------------

/** The error the engine reported for one node, if any. */
export function errorForNode(
  propagation: PropagateResponse,
  nodeId: string,
): SchemaErrorJson | null {
  return propagation.errors[nodeId] ?? null
}

/** A whole-graph error (`_graph`) - e.g. a cycle the engine refused. */
export function graphError(propagation: PropagateResponse): SchemaErrorJson | null {
  return propagation.errors._graph ?? null
}

/** Node ids the engine could not infer, in a stable order for display. */
export function erroredNodeIds(propagation: PropagateResponse): string[] {
  return Object.keys(propagation.errors).filter((id) => id !== '_graph')
}

// ---- Field-name completion ----------------------------------------------

/** Identifier characters allowed in a field reference. */
const IDENT = /[A-Za-z0-9_]/

export interface CompletionContext {
  /** The text typed so far in this word, e.g. "STAE" when the caret sits after
   * it. Only this much is matched against candidates, so completing never
   * discards text the analyst typed after the caret. */
  prefix: string
  /** First character of the word (where a completion is inserted). */
  start: number
  /** One past the last character of the word (what a completion replaces). */
  end: number
}

/** Find the identifier being completed at `caret`, if any.
 *
 * `prefix` is the part of the word *before* the caret - the text the analyst
 * has actually typed - while `start`/`end` span the whole word, so accepting a
 * completion replaces the entire word. Returning null when the caret is not
 * inside a word lets callers leave the text alone rather than popping up a list
 * at a random spot. */
export function completionContext(text: string, caret: number): CompletionContext | null {
  if (caret < 0 || caret > text.length) return null
  let start = caret
  while (start > 0 && IDENT.test(text[start - 1] ?? '')) start -= 1
  let end = caret
  while (end < text.length && IDENT.test(text[end] ?? '')) end += 1
  if (start === end) return null
  return { prefix: text.slice(start, caret), start, end }
}

/** Rank candidate field names for a partial identifier.
 *
 * Case-insensitive and forgiving - an analyst types `street` for `STREET_NAME`,
 * or `state` for `STATE`. Candidates are ranked by how the match sits in the
 * name, strongest first:
 *
 *   0  exact match            (`state` → `STATE`)
 *   1  prefix                 (`sta`  → `STATE`)
 *   2  at a word boundary     (`ate`  → `STATE`, matching the `STATE` segment)
 *   3  mid-word               (`ate`  → `LATE`)
 *
 * Within a tier, shorter names come first and ties break alphabetically, so the
 * ordering is stable and predictable. */
export function rankFieldCompletions(
  prefix: string,
  candidates: string[],
  limit = 8,
): string[] {
  const q = prefix.trim().toLowerCase()
  if (!q) return []
  const scored: { name: string; score: number }[] = []
  for (const name of candidates) {
    const lower = name.toLowerCase()
    const at = lower.indexOf(q)
    if (at === -1) continue
    const score = at === 0 ? (lower === q ? 0 : 1) : isWordStart(lower, at) ? 2 : 3
    scored.push({ name, score })
  }
  scored.sort(
    (a, b) =>
      a.score - b.score || a.name.length - b.name.length || a.name.localeCompare(b.name),
  )
  return scored.slice(0, limit).map((s) => s.name)
}

/** True when `at` starts a new segment of an identifier: after the first
 * character, or after a separator such as `_`. Column names in municipal data
 * are usually UPPER_SNAKE, so this is where an analyst expects a word to begin. */
function isWordStart(lower: string, at: number): boolean {
  return at > 0 && !/[a-z0-9]/.test(lower[at - 1] ?? '')
}

/** Apply a completion, replacing the identifier under the caret.
 * Returns null when there is no identifier to replace. */
export function applyCompletion(
  text: string,
  caret: number,
  completion: string,
): { text: string; caret: number } | null {
  const ctx = completionContext(text, caret)
  if (!ctx) return null
  return {
    text: text.slice(0, ctx.start) + completion + text.slice(ctx.end),
    caret: ctx.start + completion.length,
  }
}

// ---- Node-level summary --------------------------------------------------

/** One line describing what a node will output, for the outline and canvas. */
export function outputSummary(
  propagation: PropagateResponse,
  nodeId: string,
): { text: string; error: boolean } {
  const error = errorForNode(propagation, nodeId)
  if (error) return { text: error.hint ?? error.message, error: true }
  const fields = fieldsForNode(propagation, nodeId)
  if (fields.length === 0) return { text: 'No fields yet', error: false }
  const count = `${fields.length} field${fields.length === 1 ? '' : 's'}`
  const crs = crsForNode(propagation, nodeId)
  return { text: crs ? `${count} · ${crs}` : count, error: false }
}