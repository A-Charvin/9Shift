// Typed client for the 9Shift engine API (FastAPI).
//
// In dev, Vite proxies /api/* to the backend (see vite.config.ts), so these are
// same-origin relative fetches. Types mirror nineshift/api/schemas.py and the
// Node.describe() output in nineshift/engine/node.py.

export interface PortSpecJson {
  name: string
  label: string
  accepts_multiple: boolean
  geometry: boolean
}

export interface NodeDescribe {
  type_id: string
  display_name: string
  category: string
  description: string
  /** True for a node kept only so old flows load; the palette hides it. */
  deprecated?: boolean
  params_schema: Record<string, unknown>
  inputs: Record<string, PortSpecJson>
  outputs: Record<string, PortSpecJson>
}

export interface NodesResponse {
  nodes: NodeDescribe[]
}

export interface FunctionDescribe {
  name: string
  min_args: number
  max_args: number | null
  context: string
  returns: string
  description: string
  stateful: boolean
  terminating: boolean
  has_sql: boolean
}

export interface FunctionsResponse {
  functions: FunctionDescribe[]
}

export function fetchFunctions(signal?: AbortSignal): Promise<FunctionsResponse> {
  return getJson<FunctionsResponse>('/api/functions', signal)
}

async function errorMessage(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail.trim()) return body.detail
    if (body.detail !== undefined) return JSON.stringify(body.detail)
  } catch {
    // Fall through to the status line below.
  }
  return `${res.status} ${res.statusText}`.trim()
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal })
  if (!res.ok) throw new Error(await errorMessage(res))
  return (await res.json()) as T
}

async function postJson<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok) throw new Error(await errorMessage(res))
  return (await res.json()) as T
}

export function fetchNodes(signal?: AbortSignal): Promise<NodesResponse> {
  return getJson<NodesResponse>('/api/nodes', signal)
}

// ---- Filesystem browse + CSV peek ---------------------------------------

export interface FsEntry {
  name: string
  path: string
  is_dir: boolean
  size?: number
  ext?: string
  /** Unix mtime in seconds (newest-first sorting in the picker). */
  modified?: number
}

export interface FsListing {
  path: string
  parent: string | null
  dirs: FsEntry[]
  files: FsEntry[]
}

export interface PeekField {
  name: string
  type: string
  nullable: boolean
}

export interface PeekSuggestions {
  x_field: string | null
  y_field: string | null
}

export interface PeekResult {
  path: string
  delimiter: string
  encoding: string
  fields: PeekField[]
  suggestions: PeekSuggestions
}

export function listFiles(path?: string, signal?: AbortSignal): Promise<FsListing> {
  const query = path ? `?path=${encodeURIComponent(path)}` : ''
  return getJson<FsListing>(`/api/system/fs/list${query}`, signal)
}

export interface FsDrive {
  name: string
  path: string
}

export interface FsDrives {
  roots: FsDrive[]
}

export function listDrives(signal?: AbortSignal): Promise<FsDrives> {
  return getJson<FsDrives>('/api/system/fs/drives', signal)
}

export interface MkdirResult {
  path: string
}

/** Create one folder inside a directory the user is already browsing. */
export function createFolder(
  parent: string,
  name: string,
  signal?: AbortSignal,
): Promise<MkdirResult> {
  return postJson<MkdirResult>('/api/system/fs/mkdir', { parent, name }, signal)
}

export interface OutputsResult {
  path: string
  flow: string
}

/** This flow's output folder (created server-side on first use). */
export function getOutputsDir(flow: string, signal?: AbortSignal): Promise<OutputsResult> {
  const query = new URLSearchParams({ flow })
  return getJson<OutputsResult>(`/api/system/fs/outputs?${query.toString()}`, signal)
}

export interface ExistsResult {
  path: string
  exists: boolean
  is_dir: boolean
}

export function pathExists(path: string, signal?: AbortSignal): Promise<ExistsResult> {
  const query = new URLSearchParams({ path })
  return getJson<ExistsResult>(`/api/system/fs/exists?${query.toString()}`, signal)
}

// ---- User guide -----------------------------------------------------------

export interface GuidePage {
  id: string
  title: string
}

export function fetchGuidePages(signal?: AbortSignal): Promise<{ pages: GuidePage[] }> {
  return getJson<{ pages: GuidePage[] }>('/api/guide', signal)
}

export function fetchGuidePage(
  id: string,
  signal?: AbortSignal,
): Promise<{ id: string; markdown: string }> {
  return getJson<{ id: string; markdown: string }>(
    `/api/guide/${encodeURIComponent(id)}`,
    signal,
  )
}

async function getText(path: string, signal?: AbortSignal): Promise<string> {
  const res = await fetch(path, { signal })
  if (!res.ok) throw new Error(await errorMessage(res))
  return res.text()
}

/** One guide figure as SVG markup (rendered inline so it follows the theme). */
export function fetchGuideFigure(name: string, signal?: AbortSignal): Promise<string> {
  return getText(`/api/guide/figures/${encodeURIComponent(name)}`, signal)
}

export interface WriteTextResult {
  path: string
}

/** Save exported text (a flow file) at a path chosen in the save dialog. */
export function writeTextFile(
  path: string,
  text: string,
  signal?: AbortSignal,
): Promise<WriteTextResult> {
  return postJson<WriteTextResult>('/api/system/fs/write-text', { path, text }, signal)
}

export interface RevealResult {
  path: string
}

/** Select a written output file in the OS file manager ("Show in folder"). */
export function revealInFolder(
  path: string,
  signal?: AbortSignal,
): Promise<RevealResult> {
  return postJson<RevealResult>('/api/system/fs/reveal', { path }, signal)
}

export function peekFile(
  path: string,
  delimiter?: string,
  signal?: AbortSignal,
): Promise<PeekResult> {
  const query = new URLSearchParams({ path })
  if (delimiter) query.set('delimiter', delimiter)
  return getJson<PeekResult>(`/api/schema/peek?${query.toString()}`, signal)
}

// ---- Flow files ---------------------------------------------------------

export interface FlowListItem {
  /** Name without the `.nineshift.json` suffix. */
  name: string
  path: string
  size: number
  /** Unix mtime in seconds. */
  modified: number
}

export interface FlowListing {
  path: string
  items: FlowListItem[]
}

export function listFlows(signal?: AbortSignal): Promise<FlowListing> {
  return getJson<FlowListing>('/api/flows/list', signal)
}

export function readFlow(
  path: string,
  signal?: AbortSignal,
): Promise<{ path: string; text: string }> {
  const query = new URLSearchParams({ path })
  return getJson<{ path: string; text: string }>(
    `/api/flows/read?${query.toString()}`,
    signal,
  )
}

export function saveFlow(
  name: string,
  text: string,
  signal?: AbortSignal,
): Promise<{ path: string; name: string }> {
  return postJson<{ path: string; name: string }>('/api/flows/save', { name, text }, signal)
}

export function deleteFlow(
  path: string,
  signal?: AbortSignal,
): Promise<{ path: string; deleted: boolean }> {
  const query = new URLSearchParams({ path })
  return getJson<{ path: string; deleted: boolean }>(
    `/api/flows?${query.toString()}`,
    signal,
  )
}

// ---- Live schema propagation --------------------------------------------

export interface CrsJson {
  epsg?: number
  wkt?: string
}

export interface SchemaFieldJson {
  name: string
  type: string
  nullable?: boolean
  crs?: CrsJson | null
  metadata?: Record<string, unknown>
}

export interface SchemaJson {
  fields: SchemaFieldJson[]
  geometry_field?: string | null
  crs?: CrsJson | null
  row_count?: number | null
  provenance?: Record<string, unknown>
}

export interface SchemaErrorJson {
  message: string
  field: string | null
  hint: string | null
}

export interface PropagateResponse {
  /** Keyed `nodeId:port` - one entry per output port the engine could infer. */
  schemas: Record<string, SchemaJson>
  /** Keyed by node id; `_graph` carries whole-graph problems. */
  errors: Record<string, SchemaErrorJson>
}

export function propagateSchema(
  graph: RunGraphPayload,
  signal?: AbortSignal,
): Promise<PropagateResponse> {
  return postJson<PropagateResponse>('/api/schema/propagate', graph, signal)
}

// ---- Runs: start, poll, preview -----------------------------------------

export interface RunNodeJson {
  node_id: string
  node_type: string
  status: 'ran' | 'cached' | 'failed' | 'not_run'
  duration_ms: number
  rows: Record<string, number>
  cache_key: string | null
  message: string | null
  hint: string | null
  /** File a writer node wrote ("Show in folder"); null otherwise. */
  output_path: string | null
}

export interface RunSummaryJson {
  ran: number
  cached: number
  failed: number
  not_run: number
  total_ms: number
}

export type JobPhase = 'pending' | 'running' | 'success' | 'error'

export interface RunStatusResponse {
  job_id: string
  status: JobPhase
  log: string[]
  error: string | null
  error_hint: string | null
  nodes: RunNodeJson[]
  summary: RunSummaryJson | null
}

export interface RunStartResponse {
  job_id: string
  status: string
}

export interface PreviewColumnJson {
  name: string
  type: string
}

export interface PreviewRowsResponse {
  node_id: string
  port: string
  total_rows: number
  columns: PreviewColumnJson[]
  rows: unknown[][]
  truncated: boolean
}

export interface RunGraphPayload {
  nodes: { id: string; type: string; params: Record<string, unknown> }[]
  edges: { from: string; to: string; from_port: string; to_port: string }[]
  params: Record<string, unknown>
}

export function startRun(
  graph: RunGraphPayload,
  signal?: AbortSignal,
): Promise<RunStartResponse> {
  return postJson<RunStartResponse>('/api/run', graph, signal)
}

export function fetchRunStatus(
  jobId: string,
  signal?: AbortSignal,
): Promise<RunStatusResponse> {
  return getJson<RunStatusResponse>(`/api/run/${encodeURIComponent(jobId)}`, signal)
}

export function fetchPreviewRows(
  jobId: string,
  nodeId: string,
  port: string,
  limit = 50,
  signal?: AbortSignal,
): Promise<PreviewRowsResponse> {
  const query = new URLSearchParams({ port, limit: String(limit) })
  return getJson<PreviewRowsResponse>(
    `/api/preview/${encodeURIComponent(jobId)}/${encodeURIComponent(nodeId)}/rows?${query.toString()}`,
    signal,
  )
}

// ---- NG911 wizard -----------------------------------------------------------

export interface Ng911LayerField {
  name: string
  type: string
  length: number
  required: boolean
  domain: string
  ca_rule: string
}

export interface Ng911Layer {
  name: string
  geometry: string
  fields: Ng911LayerField[]
}

export interface Ng911Suggestion {
  target: string
  source: string
  confidence: 'high' | 'medium'
  reason: string
  value_map?: Record<string, string>
}

export interface Ng911SuggestResponse {
  layer: string
  suggestions: Ng911Suggestion[]
  local_id_candidates: string[]
  parse_candidates?: string[]
  unmatched_required: string[]
}

export interface Ng911PeekField {
  name: string
  type: string
  nullable: boolean
}

export interface Ng911PeekResponse {
  name: string
  fields: Ng911PeekField[]
  crs_epsg: number | null
  count: number | null
  rows: Record<string, unknown>[]
}

export interface Ng911PreviewResponse {
  columns: string[]
  rows: Record<string, string | null>[]
  required_nulls: Record<string, number>
  total_rows: number
}

export function fetchNg911Layers(signal?: AbortSignal): Promise<{ layers: Ng911Layer[] }> {
  return getJson<{ layers: Ng911Layer[] }>('/api/ng911/layers', signal)
}

export interface Ng911Domains {
  domains: Record<string, string[]>
  /** Domain -> source spelling -> canonical value the builder converts. */
  conversions?: Record<string, Record<string, string>>
}

export function fetchNg911Domains(signal?: AbortSignal): Promise<Ng911Domains> {
  return getJson<Ng911Domains>('/api/ng911/domains', signal)
}

export function suggestNg911Mappings(
  layer: string,
  fields: { name: string; type?: string; sample_values?: unknown[] }[],
  signal?: AbortSignal,
): Promise<Ng911SuggestResponse> {
  return postJson<Ng911SuggestResponse>('/api/ng911/suggest', { layer, fields }, signal)
}

export function peekNg911Url(
  url: string,
  where?: string,
  signal?: AbortSignal,
): Promise<Ng911PeekResponse> {
  return postJson<Ng911PeekResponse>('/api/ng911/peek-url', { url, where }, signal)
}

export function peekNg911File(
  path: string,
  signal?: AbortSignal,
): Promise<Ng911PeekResponse> {
  return postJson<Ng911PeekResponse>('/api/ng911/peek-file', { path }, signal)
}

export function previewNg911(
  layer: string,
  mappings: Record<string, unknown>[],
  rows: Record<string, unknown>[],
  opts?: {
    parseField?: string | null
    nguid?: Record<string, unknown> | null
    parity?: Record<string, unknown> | null
  },
  signal?: AbortSignal,
): Promise<Ng911PreviewResponse> {
  return postJson<Ng911PreviewResponse>(
    '/api/ng911/preview',
    {
      layer,
      mappings,
      rows,
      parse_field: opts?.parseField ?? null,
      nguid: opts?.nguid ?? null,
      parity: opts?.parity ?? null,
    },
    signal,
  )
}

export interface Ng911ParsePreviewResponse {
  rows: Record<string, string | null>[]
}

/** Split a few sample values with the real parser (Mapping step preview). */
export function parsePreviewNg911(
  field: string,
  values: string[],
  signal?: AbortSignal,
): Promise<Ng911ParsePreviewResponse> {
  return postJson<Ng911ParsePreviewResponse>(
    '/api/ng911/parse-preview',
    { field, values },
    signal,
  )
}

/** Evaluate a mapping expression over sample rows (expression editor). */
export function evalNg911Expression(
  expression: string,
  rows: Record<string, unknown>[],
  signal?: AbortSignal,
): Promise<{ values: (string | null)[] }> {
  return postJson<{ values: (string | null)[] }>(
    '/api/ng911/eval-expression',
    { expression, rows },
    signal,
  )
}

export interface Ng911ValidationCheck {
  name: string
  severity: string
  count: number
  message: string
  samples: string[]
  details?: Record<string, unknown>
}

export interface Ng911ValidationReport {
  layer: string
  rows: number
  checks: Ng911ValidationCheck[]
  summary: Record<string, number>
}

export function validateNg911(
  path: string,
  layer: string,
  signal?: AbortSignal,
): Promise<Ng911ValidationReport> {
  return postJson<Ng911ValidationReport>('/api/ng911/validate', { path, layer }, signal)
}

export interface Ng911ExportResult {
  path: string | null
  rows: number
  checks: Record<string, number>
}

/** Write the features flagged by validation into their own GeoPackage. */
export function validateExportNg911(
  path: string,
  layer: string,
  outputPath?: string,
  signal?: AbortSignal,
): Promise<Ng911ExportResult> {
  return postJson<Ng911ExportResult>(
    '/api/ng911/validate-export',
    { path, layer, output_path: outputPath },
    signal,
  )
}

export interface Ng911LayerReport {
  layer: string
  report: Ng911ValidationReport
}

/** Validate every NENA layer present in one finished file. */
export function validateNg911All(
  path: string,
  signal?: AbortSignal,
): Promise<{ layers: Ng911LayerReport[] }> {
  return postJson<{ layers: Ng911LayerReport[] }>(
    '/api/ng911/validate-all',
    { path },
    signal,
  )
}

/** NENA feature-class names inside one finished file (progress for the loop). */
export function nenaLayersInFile(
  path: string,
  signal?: AbortSignal,
): Promise<{ layers: string[] }> {
  return postJson<{ layers: string[] }>('/api/ng911/nena-layers', { path }, signal)
}

export function validateNg911Pair(
  ssapPath: string,
  rclPath: string,
  signal?: AbortSignal,
): Promise<{ pair: Ng911ValidationCheck; side?: Ng911ValidationCheck }> {
  return postJson<{ pair: Ng911ValidationCheck; side?: Ng911ValidationCheck }>(
    '/api/ng911/validate-pair',
    { ssap_path: ssapPath, rcl_path: rclPath },
    signal,
  )
}

export function validateNg911Segmentation(
  body: { rcl_path: string; polygon_path: string; polygon_layer: string; polygon_key: string },
  signal?: AbortSignal,
): Promise<{ segmentation: Ng911ValidationCheck }> {
  return postJson<{ segmentation: Ng911ValidationCheck }>(
    '/api/ng911/validate-segmentation',
    body,
    signal,
  )
}

export function validateNg911Admin(
  body: { path: string; layer: string; polygon_path: string; polygon_layer: string },
  signal?: AbortSignal,
): Promise<{ admin: Ng911ValidationCheck[] }> {
  return postJson<{ admin: Ng911ValidationCheck[] }>(
    '/api/ng911/validate-admin',
    body,
    signal,
  )
}

export function validateNg911Containment(
  body: { path: string; layer: string; polygon_path: string; polygon_layer: string },
  signal?: AbortSignal,
): Promise<{ containment: Ng911ValidationCheck }> {
  return postJson<{ containment: Ng911ValidationCheck }>(
    '/api/ng911/validate-containment',
    body,
    signal,
  )
}

export function deltaPackageNg911(
  body: {
    layer: string
    previous_gdb?: string
    previous_gpkg?: string
    current_gdb?: string
    current_gpkg?: string
  },
  signal?: AbortSignal,
): Promise<{ path: string | null; files: string[]; counts: Record<string, Record<string, number>>; message?: string }> {
  return postJson('/api/ng911/delta-package', body, signal)
}

export interface Ng911PackageLayer {
  layer: string
  gdb_path?: string
  gpkg_path?: string
  /** Authority the layer belongs to (kept separate when packaging). */
  place?: string
}

export function packageNg911(
  body: {
    gdb_path?: string
    gpkg_path?: string
    profile: Record<string, unknown>
    layers?: Ng911PackageLayer[]
  },
  signal?: AbortSignal,
): Promise<{ path: string; files: string[]; layers?: string[] }> {
  return postJson<{ path: string; files: string[]; layers?: string[] }>(
    '/api/ng911/package',
    body,
    signal,
  )
}