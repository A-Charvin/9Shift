// Pure wizard logic: config -> engine graph, profile (de)serialisation.
// The React wizard component collects answers; everything testable lives
// here so `bun test` covers graph shape without rendering.

import type { EngineGraph } from './runGraph'

export type WizardSource =
  | { kind: 'file'; path: string }
  | { kind: 'url'; url: string }

export type MappingOp = 'copy' | 'concat' | 'constant'

export interface Ng911MappingRow {
  target: string
  op: MappingOp
  sources: string[]
  separator?: string
  constant?: unknown
  value_map?: Record<string, unknown>
  /** Coded-domain fallback for values matching no conversion. */
  on_unmatched?: 'passthrough' | 'null' | 'other'
  /** Second source field used when the copied field is blank. */
  fallback?: string
  /** Advanced: DuckDB SQL expression for a Set a value row. */
  expression?: string
  /** Row was matched automatically from the source fields (not user-set). */
  suggested?: boolean
  /** The user changed this row - suggestions must not re-flag it. */
  edited?: boolean
}

export interface WizardConfig {
  place: string
  carrier: 'Bell' | 'TELUS'
  agencyId: string
  discrpAgId: string
  layer: string
  /** One or more bulk sources (files and/or service URLs), unioned pre-mapping. */
  sources: WizardSource[]
  /** Full-text source column to split with ng911.parse_address, or null. */
  parseField: string | null
  mappings: Ng911MappingRow[]
  /** Mint NGUID upstream of the builder, or null to map NGUID manually. */
  nguid: { field: string; indicator: string; agencyId: string } | null
  /** Derive Parity_L/R from ranges (RoadCenterLine), or null. */
  parity: { leftFrom: string; leftTo: string; rightFrom: string; rightTo: string } | null
  language: 'EN' | 'FR'
  gdbPath: string
  gpkgPath: string
}

const FILE_READERS: Record<string, string> = {
  csv: 'read.csv',
  tsv: 'read.csv',
  txt: 'read.csv',
  xlsx: 'read.excel',
  xls: 'read.excel',
  geojson: 'read.geojson',
  geojsonl: 'read.geojsonl',
  gpkg: 'read.geopackage',
  shp: 'read.shapefile',
}

/** Engine reader type for a file path's extension, or null if unsupported. */
export function readerTypeForPath(path: string): string | null {
  const base = path.split(/[\\/]/).pop() ?? path
  const dot = base.lastIndexOf('.')
  if (dot < 0) return null
  return FILE_READERS[base.slice(dot + 1).toLowerCase()] ?? null
}

/** Official NENA GIS Data Layers Registry indicators (STA-006 Section 7, v3 yaml). */
export const LAYER_INDICATORS: Record<string, string> = {
  SiteStructureAddressPoint: 'SSAP',
  SiteStructureAddressPolygon: 'SSAPoly',
  RoadCenterLine: 'RCL',
  PsapPolygon: 'Psap',
  PolicePolygon: 'Pol',
  FirePolygon: 'Fire',
  EmsPolygon: 'Ems',
  ProvisioningPolygon: 'Provisioning',
  A1Polygon: 'A1',
  A2Polygon: 'A2',
  A3Polygon: 'A3',
  A4Polygon: 'A4',
  A5Polygon: 'A5',
  RailroadCenterLine: 'RrCL',
  HydrologyLine: 'HydL',
  HydrologyPolygon: 'HydPoly',
  LocationMarkerPoint: 'LocMark',
  DistanceMarkerPoint: 'DistMark',
}

function utcStamp(d: Date): string {
  return d.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '')
}

/**
 * Default output file names: NG911_<Place>_<Indicator>_<UTC stamp>.gdb/.gpkg
 * (bare names land in the flow outputs folder). The delivery is a dated
 * submission, so the name carries who and when; the feature class inside
 * still takes the full layer name. `now` is injectable for tests.
 */
export function defaultOutputPaths(
  layer: string,
  place: string = '',
  now: Date = new Date(),
): { gdbPath: string; gpkgPath: string } {
  const indicator = LAYER_INDICATORS[layer] ?? layer
  const safePlace = place.replace(/[^A-Za-z0-9-_]+/g, '-').replace(/^-+|-+$/g, '')
  const base = `NG911${safePlace ? `_${safePlace}` : ''}_${indicator}_${utcStamp(now)}`
  return { gdbPath: `${base}.gdb`, gpkgPath: `${base}.gpkg` }
}

/** True when a path still carries a generated default (not user-customised). */
export function looksLikeDefaultOutputPath(path: string, layer: string): boolean {
  const base = path.split(/[\\/]/).pop() ?? path
  return (
    base === `${layer}.gdb` ||
    base === `${layer}.gpkg` ||
    base.startsWith('NG911_')
  )
}

type GraphNode = EngineGraph['nodes'][number]
type GraphEdge = EngineGraph['edges'][number]

function sourceNode(id: string, source: WizardSource): GraphNode {
  if (source.kind === 'url') {
    return { id, type: 'read.arcgis', params: { url: source.url } }
  }
  const reader = readerTypeForPath(source.path) ?? 'read.csv'
  return { id, type: reader, params: { path: source.path } }
}

/** Assemble the engine graph for one wizard run: source(s) → [union] →
 * [parse] → [parity] → [nguid] → build_layer → write.gdb + write.geopackage. */
export function buildNg911Graph(config: WizardConfig): EngineGraph {
  const nodes: GraphNode[] = []
  const edges: GraphEdge[] = []
  const sources = config.sources.length > 0 ? config.sources : []
  let prev: string

  if (sources.length <= 1) {
    const only = sources[0] ?? { kind: 'file' as const, path: '' }
    nodes.push(sourceNode('src', only))
    prev = 'src'
  } else {
    sources.forEach((source, i) => {
      nodes.push(sourceNode(`src${i}`, source))
    })
    nodes.push({ id: 'union', type: 'row.union', params: {} })
    sources.forEach((_, i) => {
      edges.push({ from: `src${i}`, to: 'union', from_port: 'out', to_port: `rows_${i}` })
    })
    prev = 'union'
  }

  const chain = (id: string, type: string, params: Record<string, unknown>) => {
    nodes.push({ id, type, params })
    edges.push({ from: prev, to: id, from_port: 'out', to_port: 'in' })
    prev = id
  }

  if (config.parseField) {
    chain('parse', 'ng911.parse_address', { field: config.parseField })
  }
  if (config.parity) {
    chain('parity', 'ng911.derive_parity', {
      left_from: config.parity.leftFrom,
      left_to: config.parity.leftTo,
      right_from: config.parity.rightFrom,
      right_to: config.parity.rightTo,
    })
  }
  if (config.nguid) {
    chain('nguid', 'ng911.nguid', {
      field: config.nguid.field,
      layer_indicator: config.nguid.indicator,
      agency_id: config.nguid.agencyId,
      name: 'NGUID',
    })
  }

  const mappings = effectiveMappings(config)
  chain('build', 'ng911.build_layer', { layer: config.layer, mappings })

  // Carrier delivery is WGS84 (EPSG:4326) - always reproject on write.
  nodes.push({
    id: 'gdb',
    type: 'write.gdb',
    params: { path: config.gdbPath, layer_name: config.layer, target_crs: 4326 },
  })
  edges.push({ from: prev, to: 'gdb', from_port: 'out', to_port: 'in' })
  nodes.push({
    id: 'gpkg',
    type: 'write.geopackage',
    params: { path: config.gpkgPath, layer_name: config.layer, target_crs: 4326 },
  })
  edges.push({ from: prev, to: 'gpkg', from_port: 'out', to_port: 'in' })

  return { nodes, edges, params: {} }
}

/** Components ng911.parse_address emits that are also target fields, per
 * layer. When a parse field is chosen these targets must copy the parsed
 * columns of the same name - mapping them at raw full-text source columns
 * would silently discard the parse. */
const PARSED_COMPONENTS_BY_LAYER: Record<string, string[]> = {
  SiteStructureAddressPoint: [
    'AddNum_Pre', 'Add_Number', 'AddNum_Suf', 'St_PreMod', 'St_PreDir',
    'St_PreTyp', 'St_PreSep', 'St_Name', 'St_PosTyp', 'St_PosDir',
    'St_PosMod', 'Unit',
  ],
  SiteStructureAddressPolygon: [
    'AddNum_Pre', 'Add_Number', 'AddNum_Suf', 'St_PreMod', 'St_PreDir',
    'St_PreTyp', 'St_PreSep', 'St_Name', 'St_PosTyp', 'St_PosDir',
    'St_PosMod', 'Unit',
  ],
  RoadCenterLine: [
    'St_PreMod', 'St_PreDir', 'St_PreTyp', 'St_PreSep', 'St_Name',
    'St_PosTyp', 'St_PosDir', 'St_PosMod',
  ],
}

/** Parsed component column names for a layer ([] when parsing can't apply). */
export function parsedComponentsForLayer(layer: string): string[] {
  return PARSED_COMPONENTS_BY_LAYER[layer] ?? []
}

/** Plain-language meaning of NENA target fields, shown under each mapping
 * row. Nobody should need the standard open beside the wizard to know
 * what A1 or St_PosTyp means. */
export const FIELD_HINTS: Record<string, string> = {
  Country: 'Country code - always CA for Canada',
  Country_L: 'Country code for the left side - always CA',
  Country_R: 'Country code for the right side - always CA',
  A1_L: 'Province or state on the left side (2 letters, for example ON)',
  A1_R: 'Province or state on the right side (2 letters, for example ON)',
  DiscrpAgID: 'Your agency ID from Step 1 - who sent this data',
  DateUpdate: 'Date and time this record last changed',
  Effective: 'Date this record takes effect (usually blank)',
  Expire: 'Date this record stops being valid (blank unless retired)',
  NGUID: 'Built as urn:emergency:uid:gis:[layer]:[your ID]:[agency domain]',
  A1: 'Province or state (2 letters, for example ON)',
  A2: 'County or regional municipality',
  A3: 'City, town or municipality name',
  A4: 'Borough, ward or unincorporated community',
  A5: 'Smallest local admin area, if your province uses it',
  AddCode: 'Extra code making this address unique in the province (up to 6 characters)',
  AddCode_L: 'Extra code for addresses on the left side of the road',
  AddCode_R: 'Extra code for addresses on the right side of the road',
  ServiceURI: 'Emergency service contact address (URI)',
  Site: 'Building or site name, if any',
  Unit: 'Apartment, suite or unit number',
  Post_Code: 'Postal code',
  AddNum_Pre: 'Part before the number (rarely used)',
  Add_Number: 'House / street number',
  AddNum_Suf: 'Letter after the number (for example the A in 123A)',
  St_PreMod: 'Modifier before the direction (for example Old or New)',
  St_PreDir: 'Direction before the street name (for example North)',
  St_PreTyp: 'Street type before the name (for example County Road 38)',
  St_PreSep: 'Linking word between direction and name (for example du in French names)',
  St_Name: 'Street name only - no type, no direction',
  St_PosTyp: 'Street type after the name (for example Street, Avenue)',
  St_PosDir: 'Direction after the street name (for example North)',
  St_PosMod: 'Modifier after the direction (for example Old or New)',
  FromAddr_L: 'Lowest house number on the left side of this road segment',
  ToAddr_L: 'Highest house number on the left side',
  FromAddr_R: 'Lowest house number on the right side',
  ToAddr_R: 'Highest house number on the right side',
  Parity_L: 'Odd (O), Even (E) or Both (B) numbers on the left',
  Parity_R: 'Odd (O), Even (E) or Both (B) numbers on the right',
  RoadClass: 'Kind of road, from the NENA list',
  SpeedLimit: 'Speed limit in km/h (numbers only)',
}

/** Canadian province/territory codes for A1 (AdministrativeLevels1).
 * The NENA domain list mixes US states with CA codes (74 values); this
 * profile is Canadian, so the wizard offers the 13 real codes. */
export const CA_PROVINCES: readonly { code: string; name: string }[] = [
  { code: 'AB', name: 'Alberta' },
  { code: 'BC', name: 'British Columbia' },
  { code: 'MB', name: 'Manitoba' },
  { code: 'NB', name: 'New Brunswick' },
  { code: 'NL', name: 'Newfoundland and Labrador' },
  { code: 'NS', name: 'Nova Scotia' },
  { code: 'NT', name: 'Northwest Territories' },
  { code: 'NU', name: 'Nunavut' },
  { code: 'ON', name: 'Ontario' },
  { code: 'PE', name: 'Prince Edward Island' },
  { code: 'QC', name: 'Quebec' },
  { code: 'SK', name: 'Saskatchewan' },
  { code: 'YT', name: 'Yukon' },
]

/** True for the A1 admin-level-1 fields (SSAP A1, RCL A1_L/A1_R). */
export function isAdminLevel1Field(fieldName: string): boolean {
  return fieldName === 'A1' || fieldName === 'A1_L' || fieldName === 'A1_R'
}

/** Help text for a target field: authored plain-language hint when known,
 * otherwise the domain constraint, otherwise nothing. */
export function fieldHint(fieldName: string, domain?: string): string {
  const known = FIELD_HINTS[fieldName]
  if (known) return known
  if (domain) return `Must be one of the values in the NENA ${domain} list`
  return ''
}

/** NENA section 4 "Conditional" tier per layer: required when applicable
 * (the YAML/template only distinguishes required vs nullable, so this is
 * transcribed from the standard's tables). Shown as "If applicable". */
export const CONDITIONAL_FIELDS: Record<string, readonly string[]> = {
  SiteStructureAddressPoint: [
    'A2', 'A3', 'A4', 'A5', 'AddCode', 'AddNum_Pre', 'Add_Number', 'AddNum_Suf',
    'AddNum_Cmp', 'DistMarker', 'St_PreMod', 'St_PreDir', 'St_PreTyp', 'St_PreSep',
    'St_Name', 'St_PosTyp', 'St_PosDir', 'St_PosMod', 'Dir_Travel', 'LSt_PreDir',
    'LSt_Name', 'LSt_Typ', 'LSt_PosDir', 'ESN', 'MSAGComm', 'LCountyID', 'Unit',
    'Place_Type',
  ],
  SiteStructureAddressPolygon: [
    'A2', 'A3', 'A4', 'A5', 'AddCode', 'AddNum_Pre', 'Add_Number', 'AddNum_Suf',
    'AddNum_Cmp', 'DistMarker', 'St_PreMod', 'St_PreDir', 'St_PreTyp', 'St_PreSep',
    'St_Name', 'St_PosTyp', 'St_PosDir', 'St_PosMod', 'Dir_Travel', 'LSt_PreDir',
    'LSt_Name', 'LSt_Typ', 'LSt_PosDir', 'ESN', 'MSAGComm', 'LCountyID', 'Unit',
    'Place_Type',
  ],
  RoadCenterLine: [
    'AdNumPre_L', 'AdNumPre_R', 'St_PreMod', 'St_PreDir', 'St_PreTyp', 'St_PreSep',
    'St_PosTyp', 'St_PosDir', 'St_PosMod', 'Dir_Travel', 'LSt_PreDir', 'LSt_Name',
    'LSt_Typ', 'LSt_PosDir', 'ESN_L', 'ESN_R', 'MSAGComm_L', 'MSAGComm_R',
    'LCntyID_L', 'LCntyID_R', 'A2_L', 'A2_R', 'AddCode_L', 'AddCode_R', 'A3_L',
    'A3_R', 'A4_L', 'A4_R', 'A5_L', 'A5_R',
  ],
}

export function isConditionalField(layer: string | undefined, fieldName: string): boolean {
  if (!layer) return false
  return (CONDITIONAL_FIELDS[layer] ?? []).includes(fieldName)
}

/** Mappings as sent to build_layer: when the wizard mints NGUID upstream,
 * the builder copies that column; a manual NGUID mapping stays untouched.
 * Derived parity (when on) likewise replaces Parity_L/R source mappings -
 * deriving and then overriding with a source column would be silent drift.
 * Parsed components (when a parse field is set) replace their targets.
 * An untouched (blank) DateUpdate constant defaults to the run timestamp -
 * DateUpdate is mandatory and identifies the feature version with NGUID. */
export function effectiveMappings(config: WizardConfig): Ng911MappingRow[] {
  const stamp = new Date().toISOString().slice(0, 19).replace('T', ' ')
  // Engine rows carry only engine keys: the wizard's UI flags (suggested)
  // are stripped here, and the node schema rejects unknown properties.
  const engineRow = (m: Ng911MappingRow): Ng911MappingRow => ({
    target: m.target,
    op: m.op,
    sources: m.sources,
    ...(m.separator !== undefined ? { separator: m.separator } : {}),
    ...(m.constant !== undefined ? { constant: m.constant } : {}),
    ...(m.value_map ? { value_map: m.value_map } : {}),
    ...(m.on_unmatched ? { on_unmatched: m.on_unmatched } : {}),
    ...(m.fallback ? { fallback: m.fallback } : {}),
    ...(m.expression ? { expression: m.expression } : {}),
  })
  let rows = config.mappings
    .map(engineRow)
    .map((m) =>
      m.target === 'DateUpdate' && m.op === 'constant' && !String(m.constant ?? '').trim()
        ? { ...m, constant: stamp }
        : m,
    )
    // Blank copy/concat rows are untouched placeholders (a required field
    // with no source picked yet): drop them so the builder reports the
    // field as unmapped instead of failing on copy arity.
    .filter(
      (m) =>
        !(m.op === 'copy' || m.op === 'concat') ||
        (m.sources ?? []).some((s) => String(s).trim()),
    )
  const replaceRow = (target: string, sources: string[]) => {
    const rest = rows.filter((m) => m.target !== target)
    rows = [...rest, { target, op: 'copy' as const, sources }]
  }
  if (config.nguid) replaceRow('NGUID', ['NGUID'])
  if (config.parity) {
    replaceRow('Parity_L', ['Parity_L'])
    replaceRow('Parity_R', ['Parity_R'])
  }
  if (config.parseField) {
    for (const component of parsedComponentsForLayer(config.layer)) {
      replaceRow(component, [component])
    }
  }
  return rows
}

/** Merge freshly suggested rows into existing user-edited mappings: an
 * existing row for the same target always wins, so re-peeking a source
 * never clobbers confirmed edits (e.g. an A1 constant). */
export function mergeMappings(
  existing: Ng911MappingRow[],
  fresh: Ng911MappingRow[],
): Ng911MappingRow[] {
  const byTarget = new Map(existing.map((m) => [m.target, m]))
  const merged = fresh.map((m) => {
    const old = byTarget.get(m.target)
    if (!old) return m
    // Re-mark an untouched row that still matches the suggestion, so the
    // "Suggested" tag survives a second peek; user edits always win.
    if (m.suggested && !old.edited && old.sources[0] === m.sources[0]) {
      return { ...old, suggested: true }
    }
    return old
  })
  const freshTargets = new Set(fresh.map((m) => m.target))
  for (const row of existing) {
    if (!freshTargets.has(row.target)) merged.push(row)
  }
  return merged
}

export interface IdFieldStats {
  total: number
  blanks: number
  distinct: number
  duplicates: number
}

/** Uniqueness/blank stats for a candidate NGUID local-ID column over sample
 * rows. NGUIDs must never change, so the wizard surfaces duplicates/blanks
 * before the user commits to a column (full-data check happens on run). */
export function idFieldStats(
  rows: Record<string, unknown>[],
  field: string,
): IdFieldStats {
  const seen = new Set<string>()
  let blanks = 0
  let nonBlank = 0
  for (const row of rows) {
    const value = row[field]
    if (value === null || value === undefined || String(value).trim() === '') {
      blanks++
    } else {
      nonBlank++
      seen.add(String(value))
    }
  }
  return {
    total: rows.length,
    blanks,
    distinct: seen.size,
    duplicates: nonBlank - seen.size,
  }
}

export function serializeProfile(config: WizardConfig): string {
  return JSON.stringify(config, null, 2)
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/** Parse a saved profile; returns null for anything malformed. */
export function parseProfile(text: string): WizardConfig | null {
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch {
    return null
  }
  if (!isRecord(raw)) return null
  const parseSource = (value: unknown): WizardSource | null => {
    if (!isRecord(value)) return null
    if (value.kind === 'url') return { kind: 'url', url: typeof value.url === 'string' ? value.url : '' }
    if (value.kind === 'file') return { kind: 'file', path: typeof value.path === 'string' ? value.path : '' }
    return null
  }
  let sources: WizardSource[] = []
  if (Array.isArray(raw.sources)) {
    sources = raw.sources.map(parseSource).filter((s): s is WizardSource => s !== null)
  } else {
    const legacy = parseSource(raw.source)
    if (legacy) sources = [legacy]
  }
  if (sources.length === 0) return null
  if (!Array.isArray(raw.mappings)) return null
  const str = (v: unknown, fallback = ''): string =>
    typeof v === 'string' ? v : fallback
  const carrier = raw.carrier === 'TELUS' ? 'TELUS' : 'Bell'
  return {
    place: str(raw.place),
    carrier,
    agencyId: str(raw.agencyId),
    discrpAgId: str(raw.discrpAgId),
    layer: str(raw.layer),
    sources,
    parseField: typeof raw.parseField === 'string' ? raw.parseField : null,
    mappings: raw.mappings as Ng911MappingRow[],
    nguid: isRecord(raw.nguid)
      ? {
          field: str(raw.nguid.field),
          indicator: str(raw.nguid.indicator),
          agencyId: str(raw.nguid.agencyId),
        }
      : null,
    parity: isRecord(raw.parity)
      ? {
          leftFrom: str(raw.parity.leftFrom),
          leftTo: str(raw.parity.leftTo),
          rightFrom: str(raw.parity.rightFrom),
          rightTo: str(raw.parity.rightTo),
        }
      : null,
    language: raw.language === 'FR' ? 'FR' : 'EN',
    gdbPath: str(raw.gdbPath),
    gpkgPath: str(raw.gpkgPath),
  }
}
