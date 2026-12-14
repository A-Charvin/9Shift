import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as Switch from '@radix-ui/react-switch'
import * as Toast from '@radix-ui/react-toast'
import * as Tooltip from '@radix-ui/react-tooltip'
import {
  fetchNg911Domains,
  fetchNg911Layers,
  deltaPackageNg911,
  peekNg911File,
  peekNg911Url,
  parsePreviewNg911,
  previewNg911,
  packageNg911,
  pathExists,
  suggestNg911Mappings,
  type Ng911Layer,
  type Ng911PreviewResponse,
} from '../api'
import { IconClose } from './Icons'
import { ExpressionEditor } from './ExpressionEditor'
import { FileBrowser } from './FileBrowser'
import type { EngineGraph } from '../workflow/runGraph'
import {
  buildNg911Graph,
  CA_PROVINCES,
  defaultOutputPaths,
  effectiveMappings,
  fieldHint,
  idFieldStats,
  isAdminLevel1Field,
  isConditionalField,
  LAYER_INDICATORS as INDICATORS,
  looksLikeDefaultOutputPath,
  type IdFieldStats,
  mergeMappings,
  parsedComponentsForLayer,
  parseProfile,
  readerTypeForPath,
  type Ng911MappingRow,
  type WizardConfig,
} from '../workflow/ng911Wizard'

const STEPS = ['Carrier & agency', 'Layer & source', 'Mapping', 'Questions', 'Preview', 'Run & package'] as const

/** Mapping rows that belong together, by target field -> family label. */
const GROUP_LABELS: Record<string, string> = {
  AdNumPre_L: 'Address range',
  FromAddr_L: 'Address range',
  ToAddr_L: 'Address range',
  AdNumPre_R: 'Address range',
  FromAddr_R: 'Address range',
  ToAddr_R: 'Address range',
  Parity_L: 'Parity',
  Parity_R: 'Parity',
  St_PreMod: 'Street name',
  St_PreDir: 'Street name',
  St_PreTyp: 'Street name',
  St_PreSep: 'Street name',
  St_Name: 'Street name',
  St_PosTyp: 'Street name',
  St_PosDir: 'Street name',
  St_PosMod: 'Street name',
  Country_L: 'Location codes',
  Country_R: 'Location codes',
  A1_L: 'Location codes',
  A1_R: 'Location codes',
  A2_L: 'Location codes',
  A2_R: 'Location codes',
  AddCode_L: 'Location codes',
  AddCode_R: 'Location codes',
  A3_L: 'Location codes',
  A3_R: 'Location codes',
  A4_L: 'Location codes',
  A4_R: 'Location codes',
  A5_L: 'Location codes',
  A5_R: 'Location codes',
  PostCode_L: 'Postal',
  PostCode_R: 'Postal',
  PostComm_L: 'Postal',
  PostComm_R: 'Postal',
}
const PROFILE_KEY = 'nineshift.ng911.profiles'
const BASKET_KEY = 'nineshift.ng911.basket'

interface BasketEntry {
  layer: string
  gdbPath: string | null
  gpkgPath: string | null
  /** Authority the layer came from (entries are keyed by layer + place). */
  place?: string
}

interface Ng911WizardProps {
  open: boolean
  onClose: () => void
  onExecute: (graph: EngineGraph) => void
  runPhase: string
  runError: string | null
  runOutputs: { gdb: string | null; gpkg: string | null }
  /** 'page' = the whole app screen (no overlay chrome); 'overlay' = modal. */
  mode?: 'overlay' | 'page'
}

interface SourceField {
  name: string
  type: string
}

function loadProfiles(): Record<string, WizardConfig> {
  try {
    const raw = localStorage.getItem(PROFILE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Record<string, unknown>
    const out: Record<string, WizardConfig> = {}
    for (const [name, value] of Object.entries(parsed)) {
      const cfg = parseProfile(JSON.stringify(value))
      if (cfg) out[name] = cfg
    }
    return out
  } catch {
    return {}
  }
}

function saveProfiles(profiles: Record<string, WizardConfig>): void {
  try {
    localStorage.setItem(PROFILE_KEY, JSON.stringify(profiles))
  } catch {
    // storage full/unavailable - profile saving is best-effort in the wizard
  }
}

// Official NENA GIS Data Layers Registry indicators (STA-006 Section 7, v3 yaml).
// (Defined in workflow/ng911Wizard.ts and imported below.)

/** Guided NG911 transform: carrier/agency → source → tiered field mapping
 * → targeted questions → preview → run FGDB+GPKG and package a zip. */
export function Ng911Wizard({ open, onClose, onExecute, runPhase, runError, runOutputs, mode = 'overlay' }: Ng911WizardProps) {
  const [step, setStep] = useState(0)
  const [layers, setLayers] = useState<Ng911Layer[]>([])
  const [domains, setDomains] = useState<Record<string, string[]>>({})
  const [conversions, setConversions] = useState<Record<string, Record<string, string>>>({})
  const [fields, setFields] = useState<SourceField[]>([])
  const [sampleRows, setSampleRows] = useState<Record<string, unknown>[]>([])
  const [localIdCandidates, setLocalIdCandidates] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [browseIndex, setBrowseIndex] = useState<number | null>(null)
  const [outputBrowse, setOutputBrowse] = useState<'gdb' | 'gpkg' | null>(null)
  const [preview, setPreview] = useState<Ng911PreviewResponse | null>(null)
  const [profiles, setProfiles] = useState<Record<string, WizardConfig>>(() => loadProfiles())
  const [addCodeDraft, setAddCodeDraft] = useState('')
  const [deltaPrevGdb, setDeltaPrevGdb] = useState('')
  const [deltaPrevGpkg, setDeltaPrevGpkg] = useState('')
  const [deltaResult, setDeltaResult] = useState<string | null>(null)
  const [basket, setBasket] = useState<BasketEntry[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(BASKET_KEY) ?? '[]') as unknown
      return Array.isArray(raw) ? (raw as BasketEntry[]) : []
    } catch {
      return []
    }
  })
  const [submissionPath, setSubmissionPath] = useState<string | null>(null)
  const [parseOpen, setParseOpen] = useState(false)
  const [parseCandidates, setParseCandidates] = useState<string[]>([])
  /** Signature of the source last read successfully (fields loaded). */
  const [readSignature, setReadSignature] = useState<string | null>(null)
  const [toast, setToast] = useState<{ title: string; desc?: string } | null>(null)
  const prevRunPhase = useRef(runPhase)
  /** Scrollable step area - each step starts at the top, never at the
   * previous step's scroll offset. */
  const bodyRef = useRef<HTMLDivElement | null>(null)
  const [parsePreviewState, setParsePreviewState] = useState<{
    field: string
    rows: Record<string, string | null>[]
  } | null>(null)

  const [config, setConfig] = useState<WizardConfig>(() => ({
    place: '',
    carrier: 'Bell',
    agencyId: '',
    discrpAgId: '',
    layer: 'SiteStructureAddressPoint',
    sources: [{ kind: 'file', path: '' }],
    parseField: null,
    mappings: [],
    nguid: null,
    parity: null,
    language: 'EN',
    gdbPath: defaultOutputPaths('SiteStructureAddressPoint').gdbPath,
    gpkgPath: defaultOutputPaths('SiteStructureAddressPoint').gpkgPath,
  }))

  useEffect(() => {
    if (!open) return
    let alive = true
    fetchNg911Layers()
      .then((res) => { if (alive) setLayers(res.layers) })
      .catch(() => { if (alive) setLayers([]) })
    fetchNg911Domains()
      .then((res) => {
        if (!alive) return
        setDomains(res.domains)
        setConversions(res.conversions ?? {})
      })
      .catch(() => {
        if (!alive) return
        setDomains({})
        setConversions({})
      })
    return () => { alive = false }
  }, [open])

  // Live split preview for the Mapping-step parse selector: run the real
  // parser over up to 3 sample values whenever the field/sample changes.
  useEffect(() => {
    const field = config.parseField
    if (!field || sampleRows.length === 0) return
    const values: string[] = []
    for (const r of sampleRows) {
      const v = String(r[field] ?? '').trim()
      if (v && !values.includes(v)) values.push(v)
      if (values.length >= 3) break
    }
    if (values.length === 0) return
    let alive = true
    parsePreviewNg911(field, values)
      .then((res) => { if (alive) setParsePreviewState({ field, rows: res.rows }) })
      .catch(() => { if (alive) setParsePreviewState(null) })
    return () => { alive = false }
  }, [config.parseField, sampleRows])

  const parsePreview =
    parsePreviewState && parsePreviewState.field === config.parseField
      ? parsePreviewState.rows
      : null

  const layerDef = useMemo(
    () => layers.find((l) => l.name === config.layer) ?? null,
    [layers, config.layer],
  )

  useEffect(() => {
    try {
      localStorage.setItem(BASKET_KEY, JSON.stringify(basket))
    } catch {
      // Storage unavailable; basket lives in-session only.
    }
  }, [basket])

  // Each wizard step starts at the top, never at the previous step's offset.
  useEffect(() => {
    bodyRef.current?.scrollTo({ top: 0 })
  }, [step])

  useEffect(() => {
    if (runPhase === 'success' && prevRunPhase.current !== 'success') {
      setToast({
        title: 'Transform complete',
        desc: `${config.layer} written to FGDB + GeoPackage.`,
      })
    }
    prevRunPhase.current = runPhase
  }, [runPhase, config.layer])

  const patchConfig = useCallback((patch: Partial<WizardConfig>) => {
    setConfig((prev) => ({ ...prev, ...patch }))
  }, [])

  const patchMapping = useCallback((index: number, patch: Partial<Ng911MappingRow>) => {
    setConfig((prev) => ({
      ...prev,
      mappings: prev.mappings.map((m, i) =>
        i === index
          // A user edit confirms the row - it is no longer an auto-suggestion.
          ? { ...m, ...patch, suggested: undefined, edited: true }
          : m,
      ),
    }))
  }, [])

  const addMappings = useCallback((targets: string[]) => {
    setConfig((prev) => {
      const existing = new Set(prev.mappings.map((m) => m.target))
      const fresh = targets
        .filter((t) => !existing.has(t))
        .map((t) => ({ target: t, op: 'copy' as const, sources: [] }))
      return fresh.length ? { ...prev, mappings: [...prev.mappings, ...fresh] } : prev
    })
  }, [])

  const removeMapping = useCallback((target: string) => {
    const wasParity = target === 'Parity_L' || target === 'Parity_R'
    setConfig((prev) => ({
      ...prev,
      mappings: prev.mappings.filter((m) => m.target !== target),
      // A removed row cannot stay referenced by derived settings.
      ...(wasParity ? { parity: null } : {}),
      ...(target === 'NGUID' ? { nguid: null } : {}),
    }))
  }, [])

  const applyPeek = useCallback(
    async (sourceFields: SourceField[], rows: Record<string, unknown>[]) => {
      setFields(sourceFields)
      setSampleRows(rows)
      const layerFields = layers.find((l) => l.name === config.layer)
      const withSamples = sourceFields.map((f) => ({
        name: f.name,
        type: f.type,
        sample_values: rows.map((r) => r[f.name]).filter((v) => v !== null && v !== undefined),
      }))
      const res = await suggestNg911Mappings(config.layer, withSamples)
      setLocalIdCandidates(res.local_id_candidates)
      setParseCandidates(res.parse_candidates ?? [])
      const byTarget = new Map(res.suggestions.map((s) => [s.target, s]))
      const rowsOut: Ng911MappingRow[] = []
      const requiredNames = (layerFields?.fields ?? []).filter((f) => f.required).map((f) => f.name)
      const pushRow = (target: string) => {
        if (rowsOut.some((r) => r.target === target)) return
        if (target.startsWith('Country')) {
          rowsOut.push({ target, op: 'constant', sources: [], constant: 'CA' })
          return
        }
        if (target === 'DiscrpAgID') {
          rowsOut.push({ target, op: 'constant', sources: [], constant: config.discrpAgId })
          return
        }
        if (target === 'DateUpdate') {
          rowsOut.push({ target, op: 'constant', sources: [], constant: '' })
          return
        }
        const suggestion = byTarget.get(target)
        rowsOut.push(
          suggestion
            ? {
                target,
                op: 'copy',
                sources: [suggestion.source],
                ...(suggestion.value_map ? { value_map: suggestion.value_map } : {}),
                suggested: true,
              }
            : { target, op: 'copy', sources: [] },
        )
      }
      requiredNames.forEach(pushRow)
      res.suggestions.forEach((s) => pushRow(s.target))
      const srcOf = (t: string) => byTarget.get(t)?.source
      const lf = srcOf('FromAddr_L')
      const lt = srcOf('ToAddr_L')
      const rf = srcOf('FromAddr_R')
      const rt = srcOf('ToAddr_R')
      // Derive when either parity side is unmapped: a lone PARITY column
      // matches Parity_R only and would otherwise leave Parity_L empty.
      const hasSourceParity = byTarget.has('Parity_L') && byTarget.has('Parity_R')
      const presetParity =
        config.layer === 'RoadCenterLine' && !config.parity &&
        lf && lt && rf && rt && !hasSourceParity
          ? { leftFrom: lf, leftTo: lt, rightFrom: rf, rightTo: rt }
          : null
      setConfig((prev) => {
        // A different source under the same layer can drop columns: prune
        // copy/concat rows whose sources no longer exist (derived parity /
        // minted NGUID rows are exempt - their sources are ignored).
        const available = new Set(sourceFields.map((f) => f.name))
        const kept = prev.mappings.filter(
          (m) =>
            (m.op !== 'copy' && m.op !== 'concat') ||
            ((m.target === 'Parity_L' || m.target === 'Parity_R') && prev.parity) ||
            (m.target === 'NGUID' && prev.nguid) ||
            (m.sources ?? []).every((s) => !String(s).trim() || available.has(s)),
        )
        const mappings = mergeMappings(kept, rowsOut)
        // Parity derivation preset (decision 14): only when the source has
        // address ranges but no complete parity fields of its own.
        const parity = prev.parity ?? presetParity
        // Full-text-only sources: keep the parser OFF by default (opt-in at
        // the top of Mapping); the best candidate is only preselected when
        // the user turns it on.
        return { ...prev, mappings, parity }
      })
    },
    [config.layer, config.parity, config.discrpAgId, layers],
  )

  // Changes whenever the loaded source would be different (re-read needed).
  const sourceSignature = JSON.stringify({ layer: config.layer, sources: config.sources })

  const doPeek = useCallback(async (): Promise<boolean> => {
    setBusy(true)
    setError(null)
    try {
      const first = config.sources[0] ?? { kind: 'file' as const, path: '' }
      if (first.kind === 'url') {
        const res = await peekNg911Url(first.url)
        await applyPeek(res.fields.map((f) => ({ name: f.name, type: f.type })), res.rows)
      } else {
        const path = first.path
        if (!path.trim()) throw new Error('Choose a data file first.')
        if (!readerTypeForPath(path)) {
          throw new Error('Unsupported file type. Use CSV, Excel, GeoJSON, GeoPackage, or Shapefile - or paste a service URL.')
        }
        const res = await peekNg911File(path)
        await applyPeek(res.fields.map((f) => ({ name: f.name, type: f.type })), res.rows)
      }
      setReadSignature(sourceSignature)
      return true
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not read that source.')
      return false
    } finally {
      setBusy(false)
    }
  }, [config.sources, applyPeek, sourceSignature])

  /** Continue also loads the source when that has not happened yet (or the
   * source changed) - forgetting the Read button must not skip mapping. */
  const handleNext = useCallback(async () => {
    if (step === 1 && readSignature !== sourceSignature) {
      const ok = await doPeek()
      if (!ok) return
    }
    setStep((s) => Math.min(STEPS.length - 1, s + 1))
  }, [step, readSignature, sourceSignature, doPeek])

  const distinctValues = useCallback(
    (fieldName: string): string[] => {
      const seen = new Set<string>()
      for (const row of sampleRows) {
        const v = row[fieldName]
        if (v !== null && v !== undefined && String(v).trim() !== '') seen.add(String(v))
        if (seen.size >= 40) break
      }
      return [...seen].sort()
    },
    [sampleRows],
  )

  // Rows whose sampled source values cannot go in as-is and would still be
  // written unchanged (passthrough policy without a fitting conversion).
  const blockedMappings = useMemo(() => {
    if (!layerDef) return []
    return config.mappings.filter((row) => {
      // Derived parity ignores the source values entirely.
      if (config.parity && (row.target === 'Parity_L' || row.target === 'Parity_R')) return false
      const field = layerDef.fields.find((f) => f.name === row.target)
      const domValues = field?.domain ? (domains[field.domain] ?? []) : []
      const autoMap = field?.domain ? (conversions[field.domain] ?? {}) : {}
      if (row.op === 'constant') {
        if (row.expression !== undefined) return false
        const value = String(row.constant ?? '').trim()
        return (
          value !== '' &&
          valueProblem(value, row.target, field, domValues, autoMap) !== null
        )
      }
      if (row.op !== 'copy' || !row.sources[0]) return false
      const problems = sampledProblems(
        row, field, domValues, distinctValues(row.sources[0]), autoMap,
      )
      if (problems.length === 0) return false
      if ((row.on_unmatched ?? 'passthrough') !== 'passthrough') return false
      return problems.some((p) => {
        const mapped = String(row.value_map?.[p.value] ?? '').trim()
        return !mapped || valueProblem(mapped, row.target, field, domValues, autoMap) !== null
      })
    })
  }, [config.mappings, config.parity, layerDef, domains, conversions, distinctValues])

  // Derivation needs all four range columns; they are pickable on the row.
  const parityRangesMissing =
    config.parity === null
      ? []
      : [
          config.parity.leftFrom,
          config.parity.leftTo,
          config.parity.rightFrom,
          config.parity.rightTo,
        ].filter((v) => !String(v ?? '').trim())

  const usedBy = useMemo(
    () =>
      Object.fromEntries(
        config.mappings
          .filter((m) => m.op === 'copy' && m.sources[0])
          .map((m) => [m.sources[0], m.target]),
      ),
    [config.mappings],
  )

  // Related NENA fields stay together in one box, so each family is filled
  // and reviewed as a unit. A family collects all its rows at the position
  // where it first appears (the list keeps model order otherwise).
  const mappingGroups = useMemo(() => {
    const groups: { label: string | null; rows: { row: Ng911MappingRow; index: number }[] }[] = []
    const byLabel = new Map<string, { rows: { row: Ng911MappingRow; index: number }[] }>()
    config.mappings.forEach((row, index) => {
      const label = GROUP_LABELS[row.target] ?? null
      if (label === null) {
        groups.push({ label: null, rows: [{ row, index }] })
        return
      }
      const existing = byLabel.get(label)
      if (existing) {
        existing.rows.push({ row, index })
        return
      }
      const group = { label, rows: [{ row, index }] }
      byLabel.set(label, group)
      groups.push(group)
    })
    return groups
  }, [config.mappings])

  const runPreview = useCallback(async () => {
    setBusy(true)
    setError(null)
    try {
      const mappings = effectiveMappings(config) as unknown as Record<string, unknown>[]
      const res = await previewNg911(config.layer, mappings, sampleRows, {
        parseField: config.parseField,
        parity: config.parity
          ? {
              left_from: config.parity.leftFrom,
              left_to: config.parity.leftTo,
              right_from: config.parity.rightFrom,
              right_to: config.parity.rightTo,
            }
          : null,
        nguid: config.nguid
          ? {
              field: config.nguid.field,
              layer_indicator: config.nguid.indicator,
              agency_id: config.nguid.agencyId,
            }
          : null,
      })
      setPreview(res)
    } catch (e) {
      const raw = e instanceof Error ? e.message : 'Preview failed.'
      setError(
        raw.includes('is not in the incoming table')
          ? `Something the mapping refers to isn't there yet - check the Mapping sources and the Parse / Derive / Mint choices in Questions. (${raw})`
          : raw,
      )
      setPreview(null)
    } finally {
      setBusy(false)
    }
  }, [config, sampleRows])

  /** Run with fresh default names (place + run timestamp) unless the user
   * customised the output paths. */
  const runTransform = useCallback(() => {
    const untouched =
      looksLikeDefaultOutputPath(config.gdbPath, config.layer) &&
      looksLikeDefaultOutputPath(config.gpkgPath, config.layer)
    const effective = untouched
      ? { ...config, ...defaultOutputPaths(config.layer, config.place) }
      : config
    if (effective !== config) {
      patchConfig({ gdbPath: effective.gdbPath, gpkgPath: effective.gpkgPath })
    }
    onExecute(buildNg911Graph(effective))
  }, [config, onExecute, patchConfig])

  /** Parity derivation toggle (lives on the Parity_L mapping row).
   *
   * The mapping rows are deliberately left untouched: `effectiveMappings`
   * substitutes the derived Parity_L/Parity_R at run time, and keeping the
   * source rows intact means turning derivation off simply falls back to
   * them (no dangling references to derived columns).
   */
  const toggleParity = useCallback((on: boolean) => {
    const rangeSrc = (t: string) =>
      config.mappings.find((m) => m.target === t)?.sources[0] ?? ''
    patchConfig({
      parity: on
        ? {
            leftFrom: rangeSrc('FromAddr_L'),
            leftTo: rangeSrc('ToAddr_L'),
            rightFrom: rangeSrc('FromAddr_R'),
            rightTo: rangeSrc('ToAddr_R'),
          }
        : null,
    })
  }, [config.mappings, patchConfig])

  const addToBasket = useCallback(() => {
    if (!runOutputs.gdb && !runOutputs.gpkg) return
    setBasket((prev) => [
      // Same layer from another authority is a separate entry - never
      // replace another place's layer.
      ...prev.filter((b) => b.layer !== config.layer || b.place !== config.place),
      {
        layer: config.layer,
        place: config.place,
        gdbPath: runOutputs.gdb,
        gpkgPath: runOutputs.gpkg,
      },
    ])
  }, [config.layer, config.place, runOutputs])

  // A successful run joins the delivery automatically: the delivery is only
  // the set of layers to package, so "add it again" would be confusing.
  useEffect(() => {
    if (runPhase === 'success' && (runOutputs.gdb || runOutputs.gpkg)) {
      // oxlint-disable-next-line react/set-state-in-effect -- the delivery list must follow a finished run
      addToBasket()
    }
  }, [runPhase, runOutputs, addToBasket])

  const runPackageSubmission = useCallback(async () => {
    setBusy(true)
    setError(null)
    try {
      // Layers whose files were deleted (outputs cleared) are dropped from
      // the delivery instead of failing the whole package on a missing path.
      const checks = await Promise.all(
        basket.flatMap((b) =>
          [b.gdbPath, b.gpkgPath]
            .filter((p): p is string => Boolean(p))
            .map(async (p) => ({ path: p, exists: (await pathExists(p)).exists })),
        ),
      )
      const missing = new Set(checks.filter((c) => !c.exists).map((c) => c.path))
      const kept =
        missing.size === 0
          ? basket
          : basket.filter(
              (b) => ![b.gdbPath, b.gpkgPath].some((p) => p && missing.has(p)),
            )
      if (missing.size > 0) {
        setBasket(kept)
        setToast({
          title: 'Removed files that no longer exist',
          desc: `${missing.size} path(s) were deleted from disk.`,
        })
      }
      if (kept.length === 0) {
        setError('Nothing left in the delivery - run a layer first.')
        return
      }
      const res = await packageNg911({
        layers: kept.map((b) => ({
          layer: b.layer,
          gdb_path: b.gdbPath ?? undefined,
          gpkg_path: b.gpkgPath ?? undefined,
          place: b.place,
        })),
        profile: config as unknown as Record<string, unknown>,
      })
      setSubmissionPath(res.path)
      setToast({ title: 'Submission package ready', desc: res.path })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Packaging failed.')
    } finally {
      setBusy(false)
    }
  }, [basket, config])

  const runDelta = useCallback(async () => {
    setBusy(true)
    setError(null)
    setDeltaResult(null)
    try {
      const res = await deltaPackageNg911({
        layer: config.layer,
        previous_gdb: deltaPrevGdb.trim() || undefined,
        previous_gpkg: deltaPrevGpkg.trim() || undefined,
        current_gdb: runOutputs.gdb ?? undefined,
        current_gpkg: runOutputs.gpkg ?? undefined,
      })
      if (res.path) {
        const counts = Object.entries(res.counts)
          .map(([ext, c]) => `${ext}: +${c.added ?? 0} ~${c.changed ?? 0} -${c.removed ?? 0}`)
          .join(' · ')
        setDeltaResult(`Delta package ready: ${res.path} (${counts})`)
      } else {
        setDeltaResult(res.message ?? 'No changes vs previous snapshot.')
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Delta packaging failed.')
    } finally {
      setBusy(false)
    }
  }, [config.layer, deltaPrevGdb, deltaPrevGpkg, runOutputs])

  const saveProfile = useCallback(() => {
    const name = config.place.trim() || config.layer
    const next = { ...profiles, [name]: config }
    setProfiles(next)
    saveProfiles(next)
  }, [config, profiles])

  const applyProfile = useCallback((name: string) => {
    const cfg = profiles[name]
    if (!cfg) return
    setConfig(cfg)
    setFields([])
    setSampleRows([])
    setPreview(null)
  }, [profiles])

  if (!open) return null

  const requiredMissing = (layerDef?.fields ?? [])
    .filter((f) => f.required)
    .filter((f) => {
      if (f.name === 'NGUID' && config.nguid) return !config.nguid.field
      // Derivation supplies both parity columns at run time.
      if ((f.name === 'Parity_L' || f.name === 'Parity_R') && config.parity) return false
      const row = config.mappings.find((m) => m.target === f.name)
      if (!row) return true
      if (row.op === 'constant') {
        // A blank DateUpdate is stamped at run time, so it is satisfied.
        return f.name !== 'DateUpdate' && String(row.constant ?? '').trim() === ''
      }
      // A seeded blank copy/concat row is present but unsatisfied.
      return (
        (row.op === 'copy' || row.op === 'concat') &&
        !(row.sources ?? []).some((s) => String(s).trim())
      )
    })
    .map((f) => f.name)

  const parseExampleRaw = config.parseField
    ? String(sampleRows.find((r) => String(r[config.parseField!] ?? '').trim())?.[config.parseField!] ?? '')
    : ''

  const derivedTargets = new Set<string>([
    ...(config.parity ? ['Parity_L', 'Parity_R'] : []),
    ...(config.nguid ? ['NGUID'] : []),
  ])

  // Parsed component columns join the source list when a parse field is
  // chosen, so Mapping can point targets at them (or back at raw columns).
  const editorFields: SourceField[] = config.parseField
    ? [
        ...fields,
        ...parsedComponentsForLayer(config.layer)
          .filter((c) => !fields.some((f) => f.name === c))
          .map((name) => ({ name, type: 'string' })),
      ]
    : fields

  const pageMode = mode === 'page'

  const renderMappingRow = (row: Ng911MappingRow, i: number) => (
    <MappingRowEditor
      key={`${row.target}-${i}`}
      row={row}
      targets={layerDef}
      fields={editorFields}
      domains={domains}
      conversions={conversions}
      distinct={row.sources[0] ? distinctValues(row.sources[0]) : []}
      derived={derivedTargets.has(row.target) && row.target !== 'NGUID' && row.target !== 'Parity_L'}
      parity={config.parity}
      onToggleParity={toggleParity}
      onParityRangesChange={(next) => patchConfig({ parity: next })}
      nguid={config.nguid}
      idCandidates={localIdCandidates}
      nguidStats={
        config.nguid?.field && sampleRows.length > 0
          ? idFieldStats(sampleRows, config.nguid.field)
          : null
      }
      nguidExample={
        config.nguid?.field && sampleRows.length > 0
          ? String(sampleRows[0]?.[config.nguid.field] ?? '')
          : ''
      }
      sampleValues={sampleRows[0] ?? {}}
      sampleRows={sampleRows}
      blankCount={
        row.sources[0]
          ? sampleRows.filter(
              (r) =>
                r[row.sources[0]] === null ||
                r[row.sources[0]] === undefined ||
                String(r[row.sources[0]]).trim() === '',
            ).length
          : 0
      }
      sampleCount={sampleRows.length}
      defaultIndicator={INDICATORS[config.layer] ?? ''}
      agencyId={config.agencyId}
      onNguidChange={(next) => patchConfig({ nguid: next })}
      language={config.language}
      onLanguageChange={(lang) => patchConfig({ language: lang })}
      usedBy={usedBy}
      onChange={(patch) => patchMapping(i, patch)}
      onRemove={
        layerDef?.fields.find((f) => f.name === row.target)?.required
          ? undefined
          : () => removeMapping(row.target)
      }
    />
  )
  return (
    <div className={pageMode ? 'wizard-page' : 'wizard-overlay'} role="dialog" aria-label="NG911 transform wizard">
      <div className={pageMode ? 'wizard wizard--page' : 'wizard'}>
        <div className="wizard__head">
          <div className="wizard__titleblock">
            <div>
              <h2 className="wizard__title">Transform to NG911</h2>
              <p className="wizard__sub">Carrier profile (Bell / TELUS) · NENA v3 · FGDB + GeoPackage</p>
            </div>
          </div>
          {!pageMode && (
            <button type="button" className="btn btn--icon" onClick={onClose} aria-label="Close wizard">
              <IconClose size={16} />
            </button>
          )}
        </div>

        <ol className="wizard__steps">
          {STEPS.map((label, i) => (
            <li key={label} className={i === step ? 'wizard__step wizard__step--active' : i < step ? 'wizard__step wizard__step--done' : 'wizard__step'}>
              <span className="wizard__stepnum" aria-hidden="true">{i + 1}</span>
              {label}
            </li>
          ))}
        </ol>

        {error && <p className="wizard__error" role="alert">{error}</p>}

        <div className="wizard__body" ref={bodyRef}>
          {step === 0 && (
            <section>
              <div className="field">
                <label className="field__label" htmlFor="wiz-place">Place / authority name</label>
                <input id="wiz-place" className="field__input" value={config.place}
                  onChange={(e) => {
                    const place = e.target.value
                    // Keep untouched default output names in sync with the place.
                    const untouched =
                      looksLikeDefaultOutputPath(config.gdbPath, config.layer) &&
                      looksLikeDefaultOutputPath(config.gpkgPath, config.layer)
                    patchConfig({
                      place,
                      ...(untouched ? defaultOutputPaths(config.layer, place) : {}),
                    })
                  }} placeholder="e.g. Frontenac" />
                <span className="field__desc">Used for saved profiles and package file names.</span>
              </div>
              <div className="field">
                <span className="field__label">Carrier</span>
                {(['Bell', 'TELUS'] as const).map((c) => (
                  <label key={c} className="wizard__radio">
                    <input type="radio" name="carrier" checked={config.carrier === c}
                      onChange={() => patchConfig({ carrier: c })} /> {c}
                  </label>
                ))}
                <span className="field__desc">Same Canadian data model either way - this sets whose onboarding values apply.</span>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="wiz-agency">Agency ID (your domain)</label>
                <input id="wiz-agency" className="field__input" value={config.agencyId}
                  onChange={(e) => patchConfig({ agencyId: e.target.value })} placeholder="e.g. frontenaccounty.ca" />
              </div>
              <div className="field">
                <label className="field__label" htmlFor="wiz-discrp">Discrepancy Agency ID</label>
                <input id="wiz-discrp" className="field__input" value={config.discrpAgId}
                  onChange={(e) => {
                    const v = e.target.value
                    // Keep an existing DiscrpAgID constant mapping in sync -
                    // it was stamped from this field at peek time.
                    patchConfig({
                      discrpAgId: v,
                      mappings: config.mappings.map((m) =>
                        m.target === 'DiscrpAgID' && m.op === 'constant'
                          ? { ...m, constant: v }
                          : m,
                      ),
                    })
                  }} placeholder="Usually your Agency ID" />
              </div>
              {Object.keys(profiles).length > 0 && (
                <div className="field">
                  <label className="field__label" htmlFor="wiz-profile">Load a saved profile</label>
                  <select id="wiz-profile" className="field__input" defaultValue=""
                    onChange={(e) => { if (e.target.value) applyProfile(e.target.value) }}>
                    <option value="">Choose…</option>
                    {Object.keys(profiles).map((name) => <option key={name} value={name}>{name}</option>)}
                  </select>
                </div>
              )}
            </section>
          )}

          {step === 1 && (
            <section>
              <div className="field">
                <label className="field__label" htmlFor="wiz-layer">NENA layer</label>
                <select id="wiz-layer" className="field__input" value={config.layer}
                  onChange={(e) => {
                    const layer = e.target.value
                    patchConfig({ layer, ...defaultOutputPaths(layer, config.place), mappings: [], nguid: null, parity: null })
                    setFields([])
                    setSampleRows([])
                  }}>
                  {layers.map((l) => (
                    <option key={l.name} value={l.name}>{l.name} ({l.geometry})</option>
                  ))}
                </select>
                <span className="field__desc">Only the layers you deliver need inputs - updates ask only for what changed.</span>
              </div>
              <div className="field">
                <span className="field__label">Source data (add several to combine them)</span>
                {config.sources.map((source, i) => (
                  <div key={i} className="wizard__sourcerow">
                    <select className="field__input wizard__sourcekind" value={source.kind}
                      aria-label={`Source ${i + 1} type`}
                      onChange={(e) => {
                        const kind = e.target.value as 'file' | 'url'
                        patchConfig({
                          sources: config.sources.map((s, j) =>
                            j === i ? (kind === 'url' ? { kind: 'url', url: '' } : { kind: 'file', path: '' }) : s,
                          ),
                        })
                      }}>
                      <option value="file">File</option>
                      <option value="url">Service URL</option>
                    </select>
                    <input className="field__input"
                      value={source.kind === 'url' ? source.url : source.path}
                      placeholder={source.kind === 'url' ? 'https://…/FeatureServer/0' : 'CSV, Excel, GeoJSON, GeoPackage or Shapefile'}
                      aria-label={`Source ${i + 1} ${source.kind === 'url' ? 'URL' : 'file'}`}
                      onChange={(e) => patchConfig({
                        sources: config.sources.map((s, j) =>
                          j === i
                            ? source.kind === 'url'
                              ? { kind: 'url', url: e.target.value }
                              : { kind: 'file', path: e.target.value }
                            : s,
                        ),
                      })} />
                    {source.kind === 'file' && (
                      <button type="button" className="btn btn--ghost field__browse"
                        onClick={() => setBrowseIndex(i)}>Browse…</button>
                    )}
                    <button type="button" className="btn btn--ghost" disabled={config.sources.length <= 1}
                      onClick={() => patchConfig({ sources: config.sources.filter((_, j) => j !== i) })}>
                      Remove
                    </button>
                  </div>
                ))}
                <span className="field__desc">
                  Several sources are combined (unioned) before mapping - they must share the same fields.
                  For URLs, use View Data Source → layer URL (ends with the layer number).
                </span>
                <button type="button" className="btn btn--ghost"
                  onClick={() => patchConfig({ sources: [...config.sources, { kind: 'file', path: '' }] })}>
                  + Add another source
                </button>
              </div>
              <button type="button" className="btn btn--outline" onClick={() => void doPeek()}
                disabled={busy || !config.sources.some((s) => (s.kind === 'file' ? s.path : s.url).trim())}>
                {busy ? 'Reading…' : 'Read fields & suggest mappings'}
              </button>
              <p className="field__hint">
                Reads the field list and a first sample of rows from your source, then suggests
                how each NENA field should be filled. You can change any suggestion in Mapping.
              </p>
              {fields.length > 0 && (
                <p className="field__hint">Found {fields.length} source fields. Continue to Mapping to confirm them.</p>
              )}
              {browseIndex !== null && (
                <FileBrowser mode="open"
                  extensions={['.csv', '.tsv', '.txt', '.xlsx', '.geojson', '.gpkg', '.shp']}
                  onCancel={() => setBrowseIndex(null)}
                  onSelect={(path) => {
                    const idx = browseIndex
                    setBrowseIndex(null)
                    patchConfig({
                      sources: config.sources.map((s, j) => (j === idx ? { kind: 'file', path } : s)),
                    })
                  }} />
              )}
              {outputBrowse !== null && (
                <FileBrowser mode="save"
                  initialPath={pathDir(outputBrowse === 'gdb' ? config.gdbPath : config.gpkgPath)}
                  extensions={outputBrowse === 'gdb' ? ['.gdb'] : ['.gpkg']}
                  defaultName={pathBase(outputBrowse === 'gdb' ? config.gdbPath : config.gpkgPath)}
                  onCancel={() => setOutputBrowse(null)}
                  onSelect={(path) => {
                    const key = outputBrowse === 'gdb' ? 'gdbPath' : 'gpkgPath'
                    setOutputBrowse(null)
                    patchConfig({ [key]: path })
                  }} />
              )}
            </section>
          )}

          {step === 2 && (
            <section>
              <div className="field">
                <div className="wizard__switchrow">
                  <Switch.Root className="ui-switch" checked={parseOpen || !!config.parseField}
                    aria-label="Split a full-text field into parts"
                    onCheckedChange={(on) => {
                      setParseOpen(on)
                      if (on) {
                        // Opt-in: preselect the best full-text candidate, but
                        // only because the user just asked for the splitter.
                        if (!config.parseField) {
                          patchConfig({ parseField: parseCandidates[0] ?? '' })
                        }
                      } else {
                        patchConfig({ parseField: null })
                      }
                    }}>
                    <Switch.Thumb className="ui-switch-thumb" />
                  </Switch.Root>
                  <span>Split a full-text field into parts first</span>
                </div>
                {(parseOpen || !!config.parseField) && (
                  <>
                    <label className="field__label" htmlFor="wiz-parse">Which field holds the full address?</label>
                    <select id="wiz-parse" className="field__input" value={config.parseField ?? ''}
                      onChange={(e) => patchConfig({ parseField: e.target.value || '' })}>
                      <option value="">Choose a field…</option>
                      {fields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                    </select>
                    <span className="field__desc">
                      Splits one field (for example Location = "2774 HOWE ISLAND DRIVE") into NENA
                      parts - house number, direction before the name, street name, street type,
                      unit - which then appear below as choices you can map from.
                    </span>
                    <span className="field__hint">
                      The splitter is heuristic - check the example before mapping. "2774 North
                      Shore Drive" becomes direction North, name Shore, type Drive; an ambiguous
                      name can land in a different part.
                    </span>
                    {parsePreview && parsePreview.length > 0 && parseExampleRaw && (
                      <div className="wizard__parsepreview">
                        <span className="field__hint">
                          Example: <code>{parseExampleRaw}</code>{' becomes:'}
                        </span>
                        <span className="wizard__parsechips">
                          {Object.entries(parsePreview[0])
                            .filter(([, v]) => v && String(v).trim())
                            .map(([k, v]) => (
                              <span key={k} className="wizard__parsechip">{k}: {v}</span>
                            ))}
                        </span>
                      </div>
                    )}
                  </>
                )}
              </div>
              {/* Parity derivation lives on the Parity_L row (advanced option there). */}
              <p className="wizard__tiernote">
                <strong>Required</strong> must be filled. <strong>If applicable</strong> is required
                when your data has that thing (for example a house number for a normal civic
                address) - Validate checks the full civic minimum before delivery.
              </p>
              {requiredMissing.length > 0 && (
                <p className="wizard__warn">Still needed (required): {requiredMissing.join(', ')}</p>
              )}
              {mappingGroups.map((group) =>
                group.label === null ? (
                  renderMappingRow(group.rows[0].row, group.rows[0].index)
                ) : (
                  <div key={`group-${group.rows[0].index}`} className="wizard__mapgroup">
                    <span className="wizard__grouplabel">{group.label}</span>
                    {group.rows.map(({ row, index }) => renderMappingRow(row, index))}
                  </div>
                ),
              )}
              <AddTargetRow
                layerDef={layerDef}
                mapped={new Set(config.mappings.map((m) => m.target))}
                onAdd={(target) => addMappings([target])}
                onRemove={removeMapping}
              />
            </section>
          )}

          {step === 3 && (
            <section>
              {/* Split-full-text now lives at the top of Mapping. */}
              {/* NGUID minting lives on the Mapping step NGUID row - no signpost needed here. */}
              {/* Parity derivation lives at the top of Mapping (RoadCenterLine). */}
              {/* Street-name language lives on the St_Name row in Mapping. */}
              {(config.layer === 'SiteStructureAddressPoint' ||
                config.layer === 'SiteStructureAddressPolygon' ||
                config.layer === 'RoadCenterLine') && (
                <div className="field">
                  <label className="field__label" htmlFor="wiz-addcode">
                    Extra code to make repeated addresses unique (AddCode)
                  </label>
                  <span className="field__desc">
                    The same street address exists in many Ontario towns - "123 Main St"
                    in yours and in the next county. So carriers expect a short code
                    (up to 6 letters or digits) on addresses that could repeat, making
                    every delivered address unique province-wide.
                  </span>
                  <span className="field__desc">
                    Repeats possible in your area? Type your county or area code and press
                    "Use for every row" (ask your 9-1-1 coordinator if you do not know it).
                    Already have codes in your data? Map your AddCode field in Mapping
                    instead - different codes per township work there too. Leave blank only
                    when repeats cannot happen; Validate warns about blanks.
                  </span>
                  <div className="field__pathrow">
                    <input id="wiz-addcode" className="field__input" value={addCodeDraft}
                      maxLength={6}
                      onChange={(e) => setAddCodeDraft(e.target.value)}
                      placeholder="e.g. FRNT01" aria-label="AddCode value for all rows" />
                    <button type="button" className="btn btn--outline"
                      disabled={!addCodeDraft.trim()}
                      onClick={() => {
                        const value = addCodeDraft.trim()
                        const targets = config.layer === 'RoadCenterLine'
                          ? ['AddCode_L', 'AddCode_R']
                          : ['AddCode']
                        patchConfig({
                          mappings: [
                            ...config.mappings.filter((m) => !targets.includes(m.target)),
                            ...targets.map((target) => ({
                              target, op: 'constant' as const, sources: [], constant: value,
                            })),
                          ],
                        })
                      }}>
                      Use for every row
                    </button>
                  </div>
                  {addCodeDraft.trim() && (
                    <span className="field__hint">
                      Result: AddCode = {addCodeDraft.trim()} on every row
                    </span>
                  )}
                  {config.mappings.filter((m) => m.target.startsWith('AddCode')).map((m) => (
                    <span key={m.target} className="field__hint">
                      {m.target}: {m.op === 'constant' ? String(m.constant ?? '') : (m.sources[0] ?? '-')}
                    </span>
                  ))}
                </div>
              )}
            </section>
          )}

          {step === 4 && (
            <section>
              {sampleRows.length > 0 ? (
                <>
                  <button type="button" className="btn btn--outline" onClick={() => void runPreview()} disabled={busy}>
                    {busy ? 'Previewing…' : 'Preview transformed sample'}
                  </button>
                  {preview && (
                    <>
                      <p className="field__hint">
                        {preview.total_rows} sample row(s). Required-field blanks:{' '}
                        {Object.entries(preview.required_nulls)
                          .map(([k, v]) => `${k}: ${v}`)
                          .join(' · ') || 'none'}
                      </p>
                      <div className="wizard__tablewrap">
                        <table className="wizard__table">
                          <thead>
                            <tr>{preview.columns.slice(0, 10).map((c) => <th key={c}>{c}</th>)}</tr>
                          </thead>
                          <tbody>
                            {preview.rows.map((row, i) => (
                              <tr key={i}>
                                {preview.columns.slice(0, 10).map((c) => <td key={c}>{row[c] ?? ''}</td>)}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}
                </>
              ) : (
                <p className="field__hint">
                  Sample preview needs sample rows - use a service URL source, or check results in the Run panel after running.
                  File sources still validate fully on run.
                </p>
              )}
            </section>
          )}

          {step === 5 && (
            <section>
              <p className="wizard__tiernote">
                One run converts <strong>one layer</strong> into its own FileGDB +
                GeoPackage. The <strong>delivery</strong> is the set of layers you send the
                carrier together: packaging puts them in one zip and merges them into a
                single FileGDB and GeoPackage.
              </p>
              <div className="field">
                <label className="field__label" htmlFor="wiz-gdb">File Geodatabase output (this run)</label>
                <div className="field__pathrow">
                  <input id="wiz-gdb" className="field__input" value={config.gdbPath}
                    onChange={(e) => patchConfig({ gdbPath: e.target.value })} />
                  <button type="button" className="btn btn--ghost field__browse"
                    onClick={() => setOutputBrowse('gdb')}>Browse…</button>
                </div>
              </div>
              <div className="field">
                <label className="field__label" htmlFor="wiz-gpkg">GeoPackage output (this run)</label>
                <div className="field__pathrow">
                  <input id="wiz-gpkg" className="field__input" value={config.gpkgPath}
                    onChange={(e) => patchConfig({ gpkgPath: e.target.value })} />
                  <button type="button" className="btn btn--ghost field__browse"
                    onClick={() => setOutputBrowse('gpkg')}>Browse…</button>
                </div>
                <span className="field__desc">
                  Default name is NG911_&lt;place&gt;_&lt;layer&gt;_&lt;timestamp&gt;, stamped when you run -
                  edit to choose your own. Bare names land in this flow's outputs folder.
                </span>
              </div>
              <div className="wizard__actions">
                <button type="button" className="btn btn--primary"
                  disabled={busy || runPhase === 'running' || runPhase === 'starting' || blockedMappings.length > 0 || requiredMissing.length > 0 || parityRangesMissing.length > 0}
                  onClick={runTransform}>
                  Run transform
                </button>
                <button type="button" className="btn btn--outline" onClick={saveProfile}>
                  Save profile for {config.place.trim() || 'this place'}
                </button>
              </div>
              <p className="field__hint">
                Status: {runPhase}{runError ? ` - ${runError}` : ''}
              </p>
              {runOutputs.gdb && <p className="field__hint">FGDB: {runOutputs.gdb}</p>}
              {runOutputs.gpkg && <p className="field__hint">GPKG: {runOutputs.gpkg}</p>}
              <div className="field">
                <span className="field__label">Delivery - what you send the carrier</span>
                <span className="field__desc">
                  Every layer in this list goes into the delivery zip. A layer is added here
                  automatically after a successful run - drop it with × or convert another
                  layer to include more. Layers from the same authority are merged into one
                  FileGDB and one GeoPackage; another authority's layers stay separate.
                </span>
                <div className="wizard__actions">
                  <button type="button" className="btn btn--ghost" onClick={() => setStep(1)}>
                    Convert another layer (back to step 2)
                  </button>
                </div>
                {basket.length === 0 ? (
                  <span className="field__hint">
                    Nothing in the delivery yet - run a layer above and it is added here.
                  </span>
                ) : (
                  <>
                    <ul className="wizard__basketlist">
                      {basket.map((b) => (
                        <li key={`${b.layer}-${b.place ?? ''}`}>
                          <span className="wizard__basketlayer">{b.layer}</span>
                          {b.place && <span className="field__hint">{b.place}</span>}
                          <span className="field__hint">
                            {[b.gdbPath, b.gpkgPath].filter(Boolean).join(' · ')}
                          </span>
                          <Tooltip.Root>
                            <Tooltip.Trigger asChild>
                              <button type="button" className="btn btn--icon wizard__concatremove"
                                aria-label={`Remove ${b.layer}${b.place ? ` (${b.place})` : ''} from the delivery`}
                                onClick={() =>
                                  setBasket((prev) =>
                                    prev.filter(
                                      (x) => x.layer !== b.layer || x.place !== b.place,
                                    ),
                                  )}>
                                ×
                              </button>
                            </Tooltip.Trigger>
                            <Tooltip.Portal>
                              <Tooltip.Content className="ui-tooltip" side="top">
                                Remove from the delivery
                              </Tooltip.Content>
                            </Tooltip.Portal>
                          </Tooltip.Root>
                        </li>
                      ))}
                    </ul>
                    <div className="wizard__actions">
                      <button type="button" className="btn btn--primary"
                        disabled={busy} onClick={() => void runPackageSubmission()}>
                        {busy ? 'Packaging…' : `Create delivery zip (${basket.length} layer${basket.length === 1 ? '' : 's'})`}
                      </button>
                    </div>
                  </>
                )}
                {submissionPath && <p className="wizard__ok">Delivery zip ready: {submissionPath}</p>}
              </div>
              {(runOutputs.gdb || runOutputs.gpkg) && (
                <div className="field">
                  <span className="field__label">Delta vs previous package (optional)</span>
                  <span className="field__desc">
                    After onboarding carriers expect deltas, not full re-sends.
                    Point at the previous run's FGDB/GPKG files: changed/added rows
                    ship fresh, removed rows ship retired with Expire set.
                  </span>
                  <input className="field__input" value={deltaPrevGdb}
                    onChange={(e) => setDeltaPrevGdb(e.target.value)}
                    placeholder="Previous .gdb (optional)" aria-label="Previous FGDB for delta" />
                  <input className="field__input" value={deltaPrevGpkg}
                    onChange={(e) => setDeltaPrevGpkg(e.target.value)}
                    placeholder="Previous .gpkg (optional)" aria-label="Previous GeoPackage for delta" />
                  <div className="wizard__actions">
                    <button type="button" className="btn btn--outline"
                      disabled={busy || !(deltaPrevGdb.trim() || deltaPrevGpkg.trim())}
                      onClick={() => void runDelta()}>
                      {busy ? 'Packaging delta…' : 'Package delta zip'}
                    </button>
                  </div>
                  {deltaResult && <p className="wizard__ok">{deltaResult}</p>}
                </div>
              )}
            </section>
          )}
        </div>

        <div className="wizard__foot">
          {!pageMode && (
            <button type="button" className="btn btn--ghost" onClick={onClose}>Close</button>
          )}
          <span className="wizard__footspacer" />
          {step === 2 && parityRangesMissing.length > 0 && (
            <span className="wizard__blocknote" role="status">
              Parity derivation needs all four address range fields - pick them on the
              Parity_L row.
            </span>
          )}
          {step === 2 && requiredMissing.length > 0 && (
            <span className="wizard__blocknote" role="status">
              Still needed (required): {requiredMissing.join(', ')} - map them or give
              them a value to continue.
            </span>
          )}
          {step === 2 && blockedMappings.length > 0 && (
            <span className="wizard__blocknote" role="status">
              {blockedMappings.length} row{blockedMappings.length === 1 ? '' : 's'} still
              carr{blockedMappings.length === 1 ? 'ies' : 'y'} values that won&apos;t fit - fix
              them or change the policy to continue.
            </span>
          )}
          <button type="button" className="btn btn--ghost" disabled={step === 0}
            onClick={() => setStep((s) => Math.max(0, s - 1))}>Back</button>
          <button type="button" className="btn btn--primary"
            disabled={
              step >= STEPS.length - 1 ||
              (step === 2 &&
                (blockedMappings.length > 0 ||
                  requiredMissing.length > 0 ||
                  parityRangesMissing.length > 0))
            }
            onClick={() => void handleNext()}>Continue</button>
        </div>
      </div>
      <Toast.Provider>
        <Toast.Root
          open={toast !== null}
          onOpenChange={(open) => {
            if (!open) setToast(null)
          }}
          className="ui-toast"
          duration={6000}
        >
          <Toast.Title className="ui-toast-title">{toast?.title}</Toast.Title>
          {toast?.desc && <Toast.Description className="ui-toast-desc">{toast.desc}</Toast.Description>}
        </Toast.Root>
        <Toast.Viewport className="ui-toast-viewport" />
      </Toast.Provider>
    </div>
  )
}

/** Plain data-kind label for a target field type (+ domain). */
function targetKind(field: { type: string; domain?: string } | undefined): string {
  const t = (field?.type ?? '').toUpperCase()
  if (t.includes('DATE') || t.includes('TIME')) return 'date'
  if (t.includes('INT') || t.includes('REAL') || t.includes('NUMERIC') || t.includes('DOUBLE') || t.includes('FLOAT')) return 'number'
  if (field?.domain) return 'code list'
  return 'text'
}

/** Plain data-kind label for a source field type (peek type names). */
function sourceKind(type: string): string {
  const t = (type ?? '').toUpperCase()
  if (t.includes('DATE') || t.includes('TIME')) return 'date'
  if (t.includes('INT') || t.includes('REAL') || t.includes('NUMERIC') || t.includes('DOUBLE') || t.includes('FLOAT')) return 'number'
  return 'text'
}

/** Numeric bounds of a RANGE domain spec, or null for coded domains. */
function rangeBounds(values: string[]): [number, number] | null {
  if (values.length !== 1 || !values[0].startsWith('RANGE:')) return null
  const [low, high] = values[0].slice('RANGE:'.length).split(':').map(Number)
  return Number.isFinite(low) && Number.isFinite(high) ? [low, high] : null
}

/**
 * Why a sampled value would not fit the target field (null = it fits).
 * Mirrors what the builder and Validate enforce: text width, value type,
 * numeric range, and coded-domain membership (province names count as
 * convertible for A1 fields).
 */
function valueProblem(
  value: string,
  target: string,
  field: { type: string; length: number; domain: string } | undefined,
  domainValues: string[],
  autoMap: Record<string, string> = {},
): 'width' | 'type' | 'range' | 'domain' | null {
  const text = String(value).trim()
  if (!text) return null
  if (field && field.length > 0 && /TEXT/i.test(field.type) && text.length > field.length) {
    return 'width'
  }
  const kind = sourceKind(field?.type ?? '')
  if (kind === 'number' && !Number.isFinite(Number(text))) return 'type'
  const bounds = rangeBounds(domainValues)
  if (bounds) {
    const n = Number(text)
    return Number.isFinite(n) && (n < bounds[0] || n > bounds[1]) ? 'range' : null
  }
  if (domainValues.length > 0) {
    const key = text.toUpperCase()
    if (domainValues.some((d) => d.toUpperCase() === key)) return null
    // The builder auto-converts known spellings (EVEN -> E, Ontario -> ON);
    // a value it will fix is not a problem. Keys ignore a trailing dot.
    const converted = autoMap[key.replace(/\.+$/, '')]
    if (
      converted !== undefined &&
      (!field || field.length === 0 || converted.length <= field.length)
    ) {
      return null
    }
    if (
      isAdminLevel1Field(target) &&
      CA_PROVINCES.some((p) => p.code === key || p.name.toUpperCase() === key)
    ) {
      return null
    }
    return 'domain'
  }
  return null
}

type ValueProblem = NonNullable<ReturnType<typeof valueProblem>>

/** Sampled values of the row's chosen source that would not fit the target. */
function sampledProblems(
  row: Ng911MappingRow,
  field: { type: string; length: number; domain: string } | undefined,
  domainValues: string[],
  distinct: string[],
  autoMap: Record<string, string> = {},
): { value: string; kind: ValueProblem }[] {
  if (row.op !== 'copy') return []
  return distinct
    .map((v) => ({
      value: v,
      kind: valueProblem(v, row.target, field, domainValues, autoMap),
    }))
    .filter((p): p is { value: string; kind: ValueProblem } => p.kind !== null)
}

/** Directory part of a UI path (undefined for a bare name). */
function pathDir(p: string): string | undefined {
  const i = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'))
  return i > 0 ? p.slice(0, i) : undefined
}

/** Last path component (file or folder name). */
function pathBase(p: string): string {
  return p.split(/[\\/]/).pop() ?? ''
}

function MappingRowEditor({
  row,
  targets,
  fields,
  domains,
  conversions,
  distinct,
  derived,
  onChange,
  nguid,
  idCandidates,
  nguidStats,
  nguidExample,
  sampleValues,
  sampleRows,
  blankCount,
  sampleCount,
  defaultIndicator,
  agencyId,
  onNguidChange,
  parity,
  onToggleParity,
  onParityRangesChange,
  language,
  onLanguageChange,
  usedBy,
  onRemove,
}: {
  row: Ng911MappingRow
  targets: Ng911Layer | null
  fields: SourceField[]
  domains: Record<string, string[]>
  /** Domain -> spelling -> canonical value the builder converts. */
  conversions: Record<string, Record<string, string>>
  distinct: string[]
  derived: boolean
  onChange: (patch: Partial<Ng911MappingRow>) => void
  /** Minting config (Questions moved here): only the NGUID row reads it. */
  nguid: WizardConfig['nguid']
  idCandidates: string[]
  nguidStats: IdFieldStats | null
  /** First sample value of the mint ID field, for the assembled example. */
  nguidExample: string
  /** First sample row (field -> value), for result previews. */
  sampleValues: Record<string, unknown>
  /** Sample rows from the source, for the expression editor. */
  sampleRows: Record<string, unknown>[]
  /** Blank values in the chosen source over the sample (required targets). */
  blankCount: number
  sampleCount: number
  defaultIndicator: string
  agencyId: string
  onNguidChange: (next: WizardConfig['nguid']) => void
  /** Parity derivation config (Parity_L row only); null = use source parity. */
  parity: WizardConfig['parity']
  onToggleParity: (on: boolean) => void
  onParityRangesChange: (next: NonNullable<WizardConfig['parity']>) => void
  /** Street-name language (St_Name row only) - drives name parsing. */
  language: WizardConfig['language']
  onLanguageChange: (lang: WizardConfig['language']) => void
  /** Source field -> target field already copying it (picker annotation). */
  usedBy: Record<string, string>
  /** Drop this optional field from the mapping (required rows have none). */
  onRemove?: () => void
}) {
  const targetField = targets?.fields.find((f) => f.name === row.target)
  const domainValues = targetField?.domain ? (domains[targetField.domain] ?? []) : []
  const autoMap = targetField?.domain ? (conversions[targetField.domain] ?? {}) : {}
  const isRangeDomain = domainValues.length === 1 && domainValues[0].startsWith('RANGE:')
  const problems = sampledProblems(row, targetField, domainValues, distinct, autoMap)
  // Only values that are neither valid codes nor known auto-convertible
  // spellings need manual fixing - valid ones pass through untouched.
  const convertValues =
    domainValues.length > 0 && !isRangeDomain
      ? distinct.filter((v) => {
          const key = String(v).trim().toUpperCase()
          if (domainValues.some((d) => d.toUpperCase() === key)) return false
          if (
            isAdminLevel1Field(row.target) &&
            CA_PROVINCES.some((p) => p.code === key || p.name.toUpperCase() === key)
          ) {
            return false
          }
          return true
        })
      : []
  // Every sampled value that cannot go in as-is: invalid codes and values
  // over the field's width/type/range. Each gets a convert input.
  const valuesToFix = [...new Set([...convertValues, ...problems.map((p) => p.value)])]
  const showValueMap = row.op === 'copy' && valuesToFix.length > 0 && !derived
  const constantProblem =
    row.op === 'constant' && String(row.constant ?? '').trim()
      ? valueProblem(String(row.constant), row.target, targetField, domainValues, autoMap)
      : null
  const attention = problems.length > 0 || constantProblem !== null
  const bounds = rangeBounds(domainValues)
  const problemReasons = [
    problems.some((p) => p.kind === 'width') && targetField
      ? `max ${targetField.length} characters`
      : '',
    problems.some((p) => p.kind === 'type') ? `must be a ${targetKind(targetField)}` : '',
    problems.some((p) => p.kind === 'range') && bounds ? `must be ${bounds[0]}-${bounds[1]}` : '',
    problems.some((p) => p.kind === 'domain') && targetField?.domain
      ? `not in the ${targetField.domain} list`
      : '',
  ].filter(Boolean).join(', ')
  const hint = fieldHint(row.target, targetField?.domain)
  const isNguidRow = row.target === 'NGUID'
  const minting = isNguidRow && nguid !== null
  const isParityL = row.target === 'Parity_L' && targets?.name === 'RoadCenterLine'
  const derivingParity = isParityL && parity !== null
  const fillOptions = (
    isNguidRow
      ? [
          { op: 'mint', label: 'Mint from ID field' },
          { op: 'copy', label: 'Existing field' },
          { op: 'constant', label: 'Set a value' },
        ]
      : [
          { op: 'copy', label: 'Existing field' },
          { op: 'concat', label: 'Combine fields' },
          { op: 'constant', label: 'Set a value' },
        ]
  ) as readonly { op: string; label: string }[]
  const isFillActive = (op: string) =>
    op === 'mint' ? minting : !minting && row.op === op
  const pickFill = (op: string) => {
    if (op === 'mint') {
      onNguidChange({
        field: (nguid?.field ?? idCandidates[0] ?? ''),
        indicator: nguid?.indicator ?? defaultIndicator,
        agencyId: nguid?.agencyId ?? agencyId,
      })
    } else {
      if (minting) onNguidChange(null)
      onChange({ op: op as Ng911MappingRow['op'] })
    }
  }
  const setCombinedSource = (idx: number, value: string) => {
    const sources = [...row.sources]
    sources[idx] = value
    onChange({ sources })
  }
  const copyPreview = (() => {
    const src = row.sources[0]
    if (!src || row.op !== 'copy') return null
    const raw = sampleValues[src]
    if (raw === null || raw === undefined || raw === '') return ''
    const mapped = row.value_map?.[String(raw)]
    return mapped ? String(mapped) : String(raw)
  })()
  const concatPreview = (() => {
    if (row.op !== 'concat' || row.sources.length === 0) return null
    if (row.sources.some((s) => !s)) return null
    return row.sources.map((s) => String(sampleValues[s] ?? '')).join(row.separator ?? ' ')
  })()
  const fieldOptions = (placeholder: string, annotateUsed = false) => (
    <>
      <option value="">{placeholder}</option>
      {fields.map((f) => {
        const kind = sourceKind(f.type)
        return (
          <option key={f.name} value={f.name}>
            {f.name}
            {annotateUsed && kind !== 'text' ? ` · ${kind}` : ''}
            {annotateUsed && usedBy[f.name] && usedBy[f.name] !== row.target
              ? ` (used for ${usedBy[f.name]})`
              : ''}
          </option>
        )
      })}
    </>
  )
  return (
    <div className={attention ? 'wizard__maprow wizard__maprow--attention' : 'wizard__maprow'}>
      <div className="wizard__targetcell">
        <span className="wizard__maptarget">
          {row.target}
          {targetField?.required && <span className="wizard__reqpill">Required</span>}
          {!targetField?.required && isConditionalField(targets?.name, row.target) && (
            <span className="wizard__condpill">If applicable</span>
          )}
          <span className="wizard__typechip">{targetKind(targetField)}</span>
          {row.suggested && !derived && <span className="wizard__suggestpill">Suggested</span>}
          {onRemove && (
            <Tooltip.Root>
              <Tooltip.Trigger asChild>
                <button type="button" className="btn btn--icon wizard__rowremove"
                  aria-label={`Remove ${row.target}`} onClick={onRemove}>×</button>
              </Tooltip.Trigger>
              <Tooltip.Portal>
                <Tooltip.Content className="ui-tooltip" side="top">
                  Remove this field from the mapping
                </Tooltip.Content>
              </Tooltip.Portal>
            </Tooltip.Root>
          )}
        </span>
        {hint && <span className="wizard__targethint">{hint}</span>}
      </div>
      {derived ? (
        <span className="field__hint wizard__derivedhint">
          Derived from the address ranges (see the Parity_L row) - nothing to pick here.
        </span>
      ) : (
        <>
        <div className="wizard__rightcell">
          {isParityL && (
            <div className="wizard__switchrow">
              <Switch.Root className="ui-switch" checked={parity !== null}
                aria-label="Derive parity from address ranges"
                onCheckedChange={(on) => onToggleParity(on)}>
                <Switch.Thumb className="ui-switch-thumb" />
              </Switch.Root>
              <span>Derive from address ranges instead of a source field</span>
            </div>
          )}
          {!derivingParity && (
          <div className="wizard__fillhead">
            <span className="field__desc">Fill using</span>
            <div className="wizard__fillseg" role="group" aria-label={`How to fill ${row.target}`}>
              {fillOptions.map((o) => (
                <button key={o.op} type="button"
                  className={isFillActive(o.op) ? 'btn btn--primary wizard__fillbtn' : 'btn btn--ghost wizard__fillbtn'}
                  aria-pressed={isFillActive(o.op)}
                  onClick={() => pickFill(o.op)}>
                  {o.label}
                </button>
              ))}
            </div>
          </div>
          )}
          </div>
          <div className="wizard__editor">
          <div className="wizard__valuecell">
            {derivingParity && parity ? (
              <div className="wizard__valuegroup">
                <span className="field__desc">
                  O = odd only, E = even only, B = both, Z = none - follows from the
                  numbers (cul-de-sac ranges included)
                </span>
                <div className="wizard__grid2">
                  {([['leftFrom', 'Left FROM'], ['leftTo', 'Left TO'], ['rightFrom', 'Right FROM'], ['rightTo', 'Right TO']] as const).map(([key, label]) => (
                    <label key={key} className="field__label">{label}
                      <select className="field__input" value={parity[key]} aria-label={`Parity ${label}`}
                        onChange={(e) => onParityRangesChange({ ...parity, [key]: e.target.value })}>
                        <option value="">Choose…</option>
                        {fields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                      </select>
                    </label>
                  ))}
                </div>
                <span className="field__hint">
                  Left and right parity both come from these ranges. Turn the switch off
                  above to use your source parity values instead.
                </span>
              </div>
            ) : minting && nguid ? (
              <div className="wizard__valuegroup">
                <span className="field__desc">Middle part of the NGUID - any unique, stable field works (OBJECTID, GlobalID, your own ID)</span>
                <select className="field__input" value={nguid.field}
                  aria-label="ID field to mint NGUID from"
                  onChange={(e) => onNguidChange({ ...nguid, field: e.target.value })}>
                  <option value="">Choose a field…</option>
                  {fields.map((f) => (
                    <option key={f.name} value={f.name}>
                      {f.name}{idCandidates.includes(f.name) ? ' ★ suggested ID field' : ''}
                    </option>
                  ))}
                </select>
                {nguidStats && (
                  <span className={nguidStats.duplicates > 0 || nguidStats.blanks > 0 ? 'wizard__warn' : 'field__hint'}>
                    Sample check: {nguidStats.distinct} distinct of {nguidStats.total} rows
                    {nguidStats.blanks > 0 ? ` · ${nguidStats.blanks} blank` : ''}
                    {nguidStats.duplicates > 0 ? ` · ${nguidStats.duplicates} duplicate` : ''}
                    {nguidStats.duplicates === 0 && nguidStats.blanks === 0 ? ' - looks unique.' : ' - pick a cleaner ID field.'}
                  </span>
                )}
                <div className="wizard__previewbox">
                  <span className="wizard__previewlabel">Result preview</span>
                  <code>
                    urn:emergency:uid:gis:{nguid.indicator}:{nguidExample || '<your ID value>'}:{nguid.agencyId}
                  </code>
                </div>
                <span className="field__hint">
                  Layer indicator + your ID + agency domain (from Step 1). Pick freely before
                  first delivery - after that it must never change.
                </span>
                <div className="wizard__grid2">
                  <label className="field__label">Layer indicator
                    <input className="field__input" value={nguid.indicator}
                      aria-label="Layer indicator in NGUID"
                      onChange={(e) => onNguidChange({ ...nguid, indicator: e.target.value })} />
                  </label>
                  <label className="field__label">Agency ID in NGUID
                    <input className="field__input" value={nguid.agencyId}
                      aria-label="Agency ID in NGUID"
                      onChange={(e) => onNguidChange({ ...nguid, agencyId: e.target.value })} />
                  </label>
                </div>
              </div>
            ) : row.op === 'constant' ? (
              <div className="wizard__valuegroup">
                <span className="field__desc">The same value in every row</span>
                <div className="wizard__switchrow">
                  <Switch.Root className="ui-switch" checked={row.expression !== undefined}
                    aria-label="Use an expression for this field"
                    onCheckedChange={(on) => onChange({ expression: on ? '' : undefined })}>
                    <Switch.Thumb className="ui-switch-thumb" />
                  </Switch.Root>
                  <span>Use an expression instead (advanced)</span>
                </div>
                {row.expression !== undefined ? (
                  <ExpressionEditor
                    target={row.target}
                    value={row.expression}
                    fields={fields}
                    sampleRows={sampleRows}
                    onChange={(next) => onChange({ expression: next })}
                  />
                ) : isAdminLevel1Field(row.target) ? (
                  <select className="field__input" value={String(row.constant ?? '')}
                    aria-label={`Value for ${row.target}`}
                    onChange={(e) => onChange({ constant: e.target.value })}>
                    <option value="">Choose a province or territory…</option>
                    {CA_PROVINCES.map((p) => (
                      <option key={p.code} value={p.code}>{p.code} - {p.name}</option>
                    ))}
                  </select>
                ) : targetKind(targetField) === 'date' ? (
                  <>
                    <div className="wizard__daterow">
                      <input type="datetime-local" step="1" className="field__input"
                        value={String(row.constant ?? '')}
                        onChange={(e) => onChange({ constant: e.target.value })}
                        aria-label={`Date and time for ${row.target}`} />
                      <button type="button" className="btn btn--ghost"
                        onClick={() => {
                          // UTC, to match the run stamp and NENA's rule for
                          // formats without a time-zone offset.
                          const iso = new Date().toISOString()
                          onChange({ constant: iso.slice(0, 19) })
                        }}>Now</button>
                    </div>
                    <span className="field__hint">
                      Date and time (UTC). No time-zone offset is stored in the output
                      (FGDB DateTime).
                      {row.target === 'DateUpdate' && !String(row.constant ?? '').trim()
                        ? ' Blank is stamped at run time.'
                        : ''}
                    </span>
                  </>
                ) : (
                  <>
                    <input className="field__input" value={String(row.constant ?? '')}
                      list={domainValues.length > 0 ? `domain-list-${row.target}` : undefined}
                      onChange={(e) => onChange({ constant: e.target.value })}
                      placeholder={row.target === 'DateUpdate' ? 'Blank = stamped at run time' : 'Type a value, for example ON'}
                      aria-label={`Value for ${row.target}`} />
                    {domainValues.length > 0 && (
                      <datalist id={`domain-list-${row.target}`}>
                        {domainValues.map((v) => <option key={v} value={v} />)}
                      </datalist>
                    )}
                  </>
                )}
                {row.expression === undefined && constantProblem && (
                  <span className="wizard__fitwarn" role="status">
                    <span className="wizard__fitdot" aria-hidden="true" />
                    This value won&apos;t fit {row.target}
                    {targetField && targetField.length > 0
                      ? ` (max ${targetField.length} characters)`
                      : ''}
                    {targetField?.domain ? ` - it must be in the ${targetField.domain} list` : ''}.
                  </span>
                )}
              </div>
            ) : row.op === 'concat' ? (
              <div className="wizard__valuegroup">
                <span className="field__desc">Combine these fields, in order</span>
                <div className="wizard__concatbuild">
                  {row.sources.map((src, idx) => (
                    <span key={idx} className="wizard__concatchip">
                      {idx > 0 && <span className="wizard__concatplus" aria-hidden="true">+</span>}
                      <select className="field__input wizard__concatsel" value={src}
                        aria-label={`Field ${idx + 1} to combine for ${row.target}`}
                        onChange={(e) => setCombinedSource(idx, e.target.value)}>
                        {fieldOptions('Choose a field…')}
                      </select>
                      {row.sources.length > 1 && (
                        <Tooltip.Root>
                          <Tooltip.Trigger asChild>
                            <button type="button" className="btn btn--icon wizard__concatremove"
                              aria-label={`Remove field ${idx + 1} for ${row.target}`}
                              onClick={() => onChange({ sources: row.sources.filter((_, i) => i !== idx) })}>
                              ×
                            </button>
                          </Tooltip.Trigger>
                          <Tooltip.Portal>
                            <Tooltip.Content className="ui-tooltip" side="top">
                              Remove field
                            </Tooltip.Content>
                          </Tooltip.Portal>
                        </Tooltip.Root>
                      )}
                    </span>
                  ))}
                  <span className="wizard__concatchip">
                    {row.sources.length > 0 && (
                      <span className="wizard__concatplus" aria-hidden="true">+</span>
                    )}
                    <select className="field__input wizard__concatsel" value=""
                      aria-label={`Add a field to combine for ${row.target}`}
                      onChange={(e) => {
                        if (e.target.value) onChange({ sources: [...row.sources, e.target.value] })
                      }}>
                      {fieldOptions('Add a field…')}
                    </select>
                  </span>
                  {row.sources.length > 0 && (
                    <label className="wizard__concatsep">
                      joined with
                      <input className="field__input wizard__concatsepinput" value={row.separator ?? ' '}
                        onChange={(e) => onChange({ separator: e.target.value })}
                        aria-label={`Text between fields for ${row.target}`} />
                    </label>
                  )}
                </div>
                {concatPreview !== null && row.sources.length > 1 && (
                  <span className="field__hint">
                    Result preview: <code>{concatPreview}</code>
                  </span>
                )}
                {concatPreview === null && row.sources.length > 1 && (
                  <span className="field__hint">Result joins: {row.sources.join(' + ')}</span>
                )}
              </div>
            ) : (
              <div className="wizard__valuegroup">
                <span className="field__desc">Copy from this field</span>
                <select className="field__input" value={row.sources[0] ?? ''}
                  onChange={(e) => onChange({ sources: e.target.value ? [e.target.value] : [] })}
                  aria-label={`Field to copy for ${row.target}`}>
                  {fieldOptions('Choose a field…', true)}
                </select>
                {targetField?.required && blankCount > 0 && (
                  <span className="wizard__warn">
                    {blankCount} of {sampleCount} sampled values are blank in this field -
                    another field may be more complete (for example NAME_FULL when the body
                    name has gaps).
                  </span>
                )}
                {targetKind(targetField) === 'text' && (
                  <label className="field__label">If blank, use (optional)
                    <select className="field__input" value={row.fallback ?? ''}
                      aria-label={`Fallback field for ${row.target}`}
                      onChange={(e) => onChange({ fallback: e.target.value || undefined })}>
                      <option value="">Nothing - keep it blank</option>
                      {fields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                    </select>
                  </label>
                )}
                {copyPreview !== null && row.sources[0] && (
                  <span className="field__hint">
                    Result preview: <code>{copyPreview || '(blank)'}</code>
                  </span>
                )}
                {problems.length > 0 && (
                  <span className="wizard__fitwarn" role="status">
                    <span className="wizard__fitdot" aria-hidden="true" />
                    {problems.length} of {distinct.length} sampled values won&apos;t fit{' '}
                    {row.target}
                    {problemReasons ? ` (${problemReasons})` : ''}:{' '}
                    {problems.slice(0, 3).map((p) => `"${p.value}"`).join(', ')}
                    {problems.length > 3 ? ` +${problems.length - 3} more` : ''} - pick
                    another field or fix them below.
                  </span>
                )}
                {domainValues.length > 0 && !isRangeDomain && row.sources[0] && (
                  <label className="wizard__policy">
                    <span className="field__desc">Values that are not valid NENA codes</span>
                    <select className="field__input" value={row.on_unmatched ?? 'passthrough'}
                      onChange={(e) => onChange({ on_unmatched: e.target.value as Ng911MappingRow['on_unmatched'] })}
                      aria-label={`Values that are not valid NENA codes for ${row.target}`}>
                      <option value="passthrough" disabled={problems.length > 0}>
                        Keep them as they are{problems.length > 0 ? ' - blocked, some values do not fit' : ''}
                      </option>
                      <option value="null">Leave them blank</option>
                      <option value="other"
                        disabled={!domainValues.some((v) => ['other', 'unknown'].includes(v.toLowerCase()))}>
                        Replace with Other / Unknown
                      </option>
                    </select>
                    <span className="field__hint">
                      For example, if your field says "Ontario" but the valid code is "ON":
                      keeping it ships "Ontario" (Validate flags it), blanking ships empty.
                    </span>
                  </label>
                )}
              </div>
            )}
            {row.target === 'St_Name' && (
              <div className="wizard__policy">
                <span className="field__desc">Street-name language (for parsing types and directions)</span>
                <div className="wizard__fillseg" role="group" aria-label="Street-name language">
                  {(['EN', 'FR'] as const).map((lang) => (
                    <button key={lang} type="button"
                      className={language === lang ? 'btn btn--primary wizard__fillbtn' : 'btn btn--ghost wizard__fillbtn'}
                      aria-pressed={language === lang}
                      onClick={() => onLanguageChange(lang)}>
                      {lang === 'EN' ? 'English' : 'Français'}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
        </>
      )}
      {showValueMap && (
        <div className="wizard__valuemap">
          <span className="field__desc">
            Fix these values - they do not fit {row.target} as they are. Type the corrected
            value for each; blank keeps it as-is (known spellings like &quot;on&quot; or
            &quot;Ontario&quot; convert automatically).
          </span>
          {domainValues.length > 0 && !isRangeDomain && (
            <datalist id={`domain-list-${row.target}`}>
              {domainValues.map((v) => <option key={v} value={v} />)}
            </datalist>
          )}
          {valuesToFix.map((v) => (
            <label key={v} className="wizard__vmrow">
              <span>{v}</span>
              <input className="field__input" value={String(row.value_map?.[v] ?? '')}
                list={domainValues.length > 0 && !isRangeDomain ? `domain-list-${row.target}` : undefined}
                onChange={(e) => onChange({
                  value_map: { ...row.value_map, [v]: e.target.value },
                })} aria-label={`Convert ${v} for ${row.target}`} />
            </label>
          ))}
        </div>
      )}
    </div>
  )
}

function AddTargetRow({
  layerDef,
  mapped,
  onAdd,
  onRemove,
}: {
  layerDef: Ng911Layer | null
  mapped: Set<string>
  onAdd: (target: string) => void
  onRemove: (target: string) => void
}) {
  const [open, setOpen] = useState(false)
  const all = layerDef?.fields ?? []
  if (all.length === 0) return null
  const optional = all.filter((f) => !f.required)
  const added = optional.filter((f) => mapped.has(f.name)).length
  return (
    <div className="wizard__addfields">
      <button type="button" className="btn btn--ghost" aria-expanded={open}
        onClick={() => setOpen((o) => !o)}>
        {open ? 'Hide field list' : `All fields (${all.length}) - ${added} optional added`}
      </button>
      {open && (
        <div className="wizard__addpanel">
          <span className="field__hint">
            Required fields are always in. Toggle any other field to add or remove it.
          </span>
          <div className="wizard__addlist">
            {all.map((f) => {
              const isMapped = mapped.has(f.name)
              return (
                <label key={f.name}
                  className={f.required ? 'wizard__additem wizard__additem--locked' : 'wizard__additem'}>
                  <input type="checkbox" checked={f.required || isMapped}
                    disabled={f.required}
                    onChange={() => (isMapped ? onRemove(f.name) : onAdd(f.name))} />
                  {f.name}
                  {f.required && <span className="wizard__addtag">required</span>}
                </label>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
