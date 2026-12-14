// Pure helpers for the node inspector form.
//
// The engine hands each node a JSON-Schema `params_schema` (properties with
// type / description / default / enum / items, plus a `required` list). These
// helpers turn that into form defaults and coerce raw input strings back into
// typed param values. Kept React-free so they're unit-testable with `bun test`.

/** Presentation hints the engine may declare on a property (``x-widget``).
 * The inspector renders from these instead of name lists (audit §7.2):
 * ``path`` (file picker), ``expression`` (SQL box), ``function`` (function
 * picker), ``field`` (one existing column), ``fields`` (a list of columns),
 * ``nested`` (object with declared properties), ``object-map`` (free
 * key/value map), ``rows`` (generic array-of-objects table), ``sort``
 * (field + direction rows) and ``output-path`` (a save destination;
 * writers also declare ``x-extensions``). Anything else falls back
 * to a plain input. */
export type WidgetKind =
  | 'path'
  | 'expression'
  | 'function'
  | 'field'
  | 'fields'
  | 'nested'
  | 'object-map'
  | 'rows'
  | 'sort'
  | 'output-path'

export interface JsonSchemaProperty {
  type?: string
  description?: string
  default?: unknown
  enum?: unknown[]
  format?: string
  'x-widget'?: WidgetKind
  'x-extensions'?: string[]
  items?: { type?: string; properties?: Record<string, JsonSchemaProperty> }
  properties?: Record<string, JsonSchemaProperty>
}

export interface ParamsSchema {
  type?: string
  properties?: Record<string, JsonSchemaProperty>
  required?: string[]
  additionalProperties?: boolean
}

/** Narrow an untyped schema blob from the API into a ParamsSchema. */
export function asSchema(schema: Record<string, unknown> | undefined): ParamsSchema {
  return (schema ?? {}) as ParamsSchema
}

/** Initial param values for a freshly-added node.
 *
 * Each property's declared default is used when it has one. A **required**
 * property with no default is seeded with a sensible first value - the first
 * enum choice, `false` for a boolean, `0` for a number - so a node is never
 * born invalid (the engine rejects a missing required param at construction,
 * which would otherwise make a just-added node unusable until the user fills
 * every required field). */
export function defaultsFromSchema(schema: ParamsSchema): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  const required = new Set(schema.required ?? [])
  for (const [key, prop] of Object.entries(schema.properties ?? {})) {
    if (!prop || typeof prop !== 'object') continue
    if ('default' in prop) {
      out[key] = prop.default
      continue
    }
    if (!required.has(key)) continue
    if (prop.enum && prop.enum.length > 0) {
      out[key] = prop.enum[0]
    } else if (prop.type === 'boolean') {
      out[key] = false
    } else if (prop.type === 'integer' || prop.type === 'number') {
      out[key] = 0
    } else if (prop.type === 'string') {
      out[key] = ''
    } else if (prop.type === 'array') {
      // A required array (e.g. Manage Attributes' `rows`) must be present as an
      // empty array, or the engine's schema check rejects the node at
      // construction with "'rows' is a required property". The node's own
      // infer_schema then gives the friendly "add a row" hint instead.
      out[key] = []
    }
  }
  return out
}

/** Coerce a raw form string into a typed param value for the given property.
 * Returns `undefined` for an empty number so the key can be dropped. */
export function coerceValue(prop: JsonSchemaProperty, raw: string): unknown {
  if (prop.enum) return raw
  switch (prop.type) {
    case 'integer':
    case 'number': {
      const trimmed = raw.trim()
      if (trimmed === '') return undefined
      const n = Number(trimmed)
      return Number.isNaN(n) ? raw : n
    }
    case 'array':
      return raw
        .split(',')
        .map((s) => s.trim())
        .filter((s) => s.length > 0)
    case 'boolean':
      return raw === 'true'
    default:
      return raw
  }
}

/** Render a param value back into the string shown in a text/number input. */
export function toInputString(value: unknown): string {
  if (value === undefined || value === null) return ''
  if (Array.isArray(value)) return value.join(', ')
  return String(value)
}

/** True when a param property is a plain object map (e.g. Rename Fields'
 * `renames`, `{oldName: newName}`) - rendered as a key/value row editor. */
export function isObjectMap(prop: JsonSchemaProperty): boolean {
  return prop.type === 'object'
}

/** True when a param property is an array of objects (e.g. Sort Rows' `sort`,
 * `[{field, ascending}]`) - rendered as a repeatable row editor. */
export function isObjectList(prop: JsonSchemaProperty): boolean {
  return prop.type === 'array' && prop.items?.type === 'object'
}

/** The widget a property should render with.
 *
 * A declared ``x-widget`` hint (filled in by the engine's ``describe()``,
 * declared explicitly by newer nodes) always wins. Without one, the widget
 * is derived from the property's *shape* only - object-with-properties is
 * ``nested``, a bare object is ``object-map``, an array of objects is
 * ``rows`` (or ``sort`` for the field+direction shape). There is deliberately
 * no name-based fallback: a plain string is a text input, so a new
 * column-reference param gets a field picker only when the engine says so. */
export function widgetFor(prop: JsonSchemaProperty): WidgetKind | undefined {
  if (prop['x-widget']) return prop['x-widget']
  if (prop.format === 'field') return 'field'
  if (prop.type === 'object') return prop.properties ? 'nested' : 'object-map'
  if (isObjectList(prop)) return isSortShape(prop) ? 'sort' : 'rows'
  return undefined
}

/** True when a property is the Sort Rows shape (`field` + `ascending`). */
export function isSortShape(prop: JsonSchemaProperty): boolean {
  const cols = objectListColumns(prop)
  if (!cols) return false
  const keys = Object.keys(cols).sort()
  return keys.length === 2 && keys[0] === 'ascending' && keys[1] === 'field'
}

/** True when a property references one existing column (a ``field`` widget)
 * and should therefore offer the available field names for completion. */
export function isFieldRef(prop: JsonSchemaProperty): boolean {
  return widgetFor(prop) === 'field'
}

/** An editable rename row. `to` may be empty while the user is mid-edit. */
export interface RenameRow {
  from: string
  to: string
}

/** An editable sort-key row. */
export interface SortRow {
  field: string
  ascending: boolean
}

/** Expand a `renames` object into editable rows. Missing/blank → one empty row
 * so the editor always shows somewhere to type. */
export function renameRowsFrom(value: unknown): RenameRow[] {
  const obj = value && typeof value === 'object' && !Array.isArray(value) ? value : {}
  const rows = Object.entries(obj as Record<string, unknown>).map(([from, to]) => ({
    from,
    to: to == null ? '' : String(to),
  }))
  return rows.length > 0 ? rows : [{ from: '', to: '' }]
}

/** Collapse editable rename rows back into the `{from: to}` object the engine
 * expects. Rows with a blank source are dropped; a blank target is kept so the
 * engine can reject it with a fixable hint. */
export function renamesFrom(rows: RenameRow[]): Record<string, string> {
  const out: Record<string, string> = {}
  for (const row of rows) {
    const from = row.from.trim()
    if (from === '') continue
    out[from] = row.to
  }
  return out
}

/** Expand a `sort` array into editable rows. Missing/empty → one default row. */
export function sortRowsFrom(value: unknown): SortRow[] {
  const arr = Array.isArray(value) ? value : []
  const rows = arr.map((item) => {
    const rec = (item ?? {}) as Record<string, unknown>
    return {
      field: rec.field == null ? '' : String(rec.field),
      ascending: rec.ascending !== false,
    }
  })
  return rows.length > 0 ? rows : [{ field: '', ascending: true }]
}

/** Collapse editable sort rows back into the `[{field, ascending}]` array the
 * engine expects. Rows with a blank field are dropped. */
export function sortFrom(rows: SortRow[]): { field: string; ascending: boolean }[] {
  const out: { field: string; ascending: boolean }[] = []
  for (const row of rows) {
    const field = row.field.trim()
    if (field === '') continue
    out.push({ field, ascending: row.ascending })
  }
  return out
}

// ---- Generic array-of-objects rows (schema-driven) ----------------------
//
// Sort Rows' `sort` and Manage Attributes' `rows` are both arrays of objects,
// but with different columns. The editor must render each row type's real
// columns from the schema rather than assuming the sort shape - otherwise a
// Manage Attributes row is written with `field`/`ascending` and the engine
// rejects it. These helpers turn an array-of-objects property into typed rows.

/** The per-column schema of an array-of-objects param, or null if it is not one. */
export function objectListColumns(
  prop: JsonSchemaProperty,
): Record<string, JsonSchemaProperty> | null {
  if (prop.type !== 'array' || prop.items?.type !== 'object') return null
  return prop.items.properties ?? {}
}

/** One editable row: a map of column name → string value (kept as text while
 * editing; coerced on commit). */
export type GenericRow = Record<string, string>

/** Expand an array-of-objects value into editable rows, one per existing item,
 * plus one blank row so there is always somewhere to type. Missing columns are
 * filled with '' so every row has every field. */
export function genericRowsFrom(
  value: unknown,
  columns: Record<string, JsonSchemaProperty>,
): GenericRow[] {
  const keys = Object.keys(columns)
  const arr = Array.isArray(value) ? value : []
  const rows: GenericRow[] = arr.map((item) => {
    const rec = (item ?? {}) as Record<string, unknown>
    const row: GenericRow = {}
    for (const key of keys) {
      const v = rec[key]
      row[key] = v == null ? '' : String(v)
    }
    return row
  })
  rows.push(Object.fromEntries(keys.map((k) => [k, ''])) as GenericRow)
  return rows
}

/** Coerce one row's text values into typed param values for the given columns.
 * A blank number is dropped (undefined) so the key can be omitted; a blank
 * string is kept as '' so the engine can reject it with a fixable hint. */
function coerceRow(
  row: GenericRow,
  columns: Record<string, JsonSchemaProperty>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [key, prop] of Object.entries(columns)) {
    const raw = row[key] ?? ''
    if (prop.enum) {
      if (raw !== '') out[key] = raw
      continue
    }
    switch (prop.type) {
      case 'integer':
      case 'number': {
        const trimmed = raw.trim()
        if (trimmed === '') continue
        const n = Number(trimmed)
        out[key] = Number.isNaN(n) ? raw : n
        break
      }
      case 'boolean':
        out[key] = raw === 'true'
        break
      default:
        out[key] = raw
    }
  }
  return out
}

/** Collapse editable generic rows back into the array-of-objects the engine
 * expects. A row is kept when any column is non-blank; fully blank rows (the
 * trailing "add" row) are dropped. */
export function genericFrom(
  rows: GenericRow[],
  columns: Record<string, JsonSchemaProperty>,
): Record<string, unknown>[] {
  const out: Record<string, unknown>[] = []
  for (const row of rows) {
    const hasContent = Object.values(row).some((v) => v.trim() !== '')
    if (!hasContent) continue
    out.push(coerceRow(row, columns))
  }
  return out
}