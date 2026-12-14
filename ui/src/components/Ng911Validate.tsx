import { useEffect, useState } from 'react'
import {
  fetchNg911Layers,
  nenaLayersInFile,
  validateExportNg911,
  validateNg911,
  validateNg911Pair,
  validateNg911Admin,
  validateNg911Containment,
  validateNg911Segmentation,
  type Ng911ExportResult,
  type Ng911Layer,
  type Ng911LayerReport,
  type Ng911ValidationCheck,
  type Ng911ValidationReport,
} from '../api'

const SEGMENTATION_KEYS: Record<string, string> = {
  A1Polygon: 'A1',
  A2Polygon: 'A2',
  A3Polygon: 'A3',
  A4Polygon: 'A4',
  A5Polygon: 'A5',
  PsapPolygon: 'ServiceURN',
  PolicePolygon: 'ServiceURN',
  FirePolygon: 'ServiceURN',
  EmsPolygon: 'ServiceURN',
  ServiceBoundaryPolygon: 'ServiceURN',
  ProvisioningPolygon: 'NGUID',
  SiteStructureAddressPolygon: 'NGUID',
}
import { FileBrowser } from './FileBrowser'
import { IconClose } from './Icons'


const SEVERITY_CLASS: Record<string, string> = {
  Critical: 'valsev valsev--critical',
  Severe: 'valsev valsev--severe',
  Warning: 'valsev valsev--warning',
}

/** Broad meaning of each check family, shown in the Validate view. */
const CHECK_HELP: { title: string; text: string }[] = [
  {
    title: 'Schema',
    text: 'Field presence, data types, text widths, coded domains and required-field nullability against the NENA v3 model - what a carrier schema gate checks.',
  },
  {
    title: 'Identity and required values',
    text: 'NGUID uniqueness and URN format, and required fields that are empty on some rows.',
  },
  {
    title: 'Geometry',
    text: 'Geometry type per layer, NULL geometry, WGS84 projection, short or duplicated features, self-intersections and sliver polygons.',
  },
  {
    title: 'Address ranges and parity',
    text: 'Reversed or negative ranges, single-point ranges, gaps and overlaps between connected segments of the same street, parity mismatches, and range continuity across the network.',
  },
  {
    title: 'Cross-layer',
    text: 'Civic addresses inside their road segment range (fishbone), point side of the road, road segmentation at boundary polygons, admin attributes versus polygon, and point/road containment.',
  },
]

/** One severity-sorted check table (shared by single and all-layer modes). */
function CheckTable({ checks }: { checks: Ng911ValidationCheck[] }) {
  if (checks.length === 0) {
    return (
      <p className="wizard__ok">
        No issues found - this layer passes the mechanical carrier checks.
      </p>
    )
  }
  return (
    <table className="wizard__table">
      <thead>
        <tr><th>Severity</th><th>Check</th><th>Count</th><th>Detail</th></tr>
      </thead>
      <tbody>
        {checks.map((c) => (
          <tr key={c.name}>
            <td><span className={SEVERITY_CLASS[c.severity] ?? 'valsev'}>{c.severity}</span></td>
            <td>{c.name}</td>
            <td>{c.count}</td>
            <td>
              {c.message}
              {c.samples.length > 0 && (
                <span className="field__hint"> Examples: {c.samples.slice(0, 3).join(' · ')}</span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Post-transform QC: validate a finished FGDB/GPKG layer on its own -
 * separate from transformation, exactly as a carrier would receive it. */
export function Ng911Validate({ onClose }: { onClose: () => void }) {
  const [layers, setLayers] = useState<Ng911Layer[]>([])
  const [layer, setLayer] = useState('SiteStructureAddressPoint')
  const [path, setPath] = useState('')
  const [roadsPath, setPaths] = useState('')
  const [browseTarget, setBrowseTarget] = useState<'main' | 'roads' | 'seg' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [report, setReport] = useState<Ng911ValidationReport | null>(null)
  const [allLayers, setAllLayers] = useState(false)
  const [layerReports, setLayerReports] = useState<Ng911LayerReport[]>([])
  const [progress, setProgress] = useState<{ layer: string; index: number; total: number } | null>(null)
  const [exportBrowse, setExportBrowse] = useState(false)
  const [exportResult, setExportResult] = useState<Ng911ExportResult | null>(null)
  const [pair, setPair] = useState<Ng911ValidationReport['checks'][number] | null>(null)
  const [side, setSide] = useState<Ng911ValidationCheck | null>(null)
  const [segPath, setSegPath] = useState('')
  const [segLayer, setSegLayer] = useState('A3Polygon')
  const [segKey, setSegKey] = useState('A3')
  const [segResult, setSegResult] = useState<Ng911ValidationCheck | null>(null)
  const [adminChecks, setAdminChecks] = useState<Ng911ValidationCheck[]>([])
  const [containment, setContainment] = useState<Ng911ValidationCheck | null>(null)

  useEffect(() => {
    let alive = true
    fetchNg911Layers()
      .then((res) => { if (alive) setLayers(res.layers) })
      .catch(() => { if (alive) setLayers([]) })
    return () => { alive = false }
  }, [])

  const runChecks = async () => {
    setBusy(true)
    setError(null)
    setPair(null)
    setSide(null)
    setSegResult(null)
    setAdminChecks([])
    setContainment(null)
    setLayerReports([])
    setProgress(null)
    setExportResult(null)
    try {
      if (allLayers) {
        // Validate one layer at a time so progress and results appear as
        // they finish (each layer can take a minute on large files).
        const { layers: names } = await nenaLayersInFile(path)
        setReport(null)
        for (let i = 0; i < names.length; i++) {
          setProgress({ layer: names[i], index: i + 1, total: names.length })
          const layerReport = await validateNg911(path, names[i])
          setLayerReports((prev) => [...prev, { layer: names[i], report: layerReport }])
        }
        return
      }
      const res = await validateNg911(path, layer)
      setReport(res)
      if (layer === 'SiteStructureAddressPoint' && roadsPath.trim()) {
        const pairRes = await validateNg911Pair(path, roadsPath.trim())
        setPair(pairRes.pair)
        setSide(pairRes.side ?? null)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Validation failed.')
      setReport(null)
    } finally {
      setBusy(false)
      setProgress(null)
    }
  }

  const runExport = async (outputPath: string) => {
    setBusy(true)
    setError(null)
    try {
      const res = await validateExportNg911(path, layer, outputPath)
      setExportResult(res)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Export failed.')
    } finally {
      setBusy(false)
    }
  }

  const runSegmentation = async () => {    setBusy(true)
    setError(null)
    try {
      const res = await validateNg911Segmentation({
        rcl_path: path,
        polygon_path: segPath.trim(),
        polygon_layer: segLayer,
        polygon_key: segKey.trim(),
      })
      setSegResult(res.segmentation)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Segmentation check failed.')
      setSegResult(null)
    } finally {
      setBusy(false)
    }
  }

  const runBoundary = async (mode: 'admin' | 'containment') => {
    setBusy(true)
    setError(null)
    try {
      const body = {
        path, layer,
        polygon_path: segPath.trim(),
        polygon_layer: segLayer,
      }
      if (mode === 'admin') {
        const res = await validateNg911Admin(body)
        setAdminChecks(res.admin)
      } else {
        const res = await validateNg911Containment(body)
        setContainment(res.containment)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Boundary check failed.')
    } finally {
      setBusy(false)
    }
  }

  const allChecks = [
    ...(pair ? [pair] : []),
    ...(side ? [side] : []),
    ...(segResult ? [segResult] : []),
    ...adminChecks,
    ...(containment ? [containment] : []),
    ...(report?.checks ?? []),
  ].sort((a, b) => {
    const rank = (s: string) => (s === 'Critical' ? 0 : s === 'Severe' ? 1 : 2)
    return rank(a.severity) - rank(b.severity) || b.count - a.count
  })

  return (
    <div className="wizard-page">
      <div className="wizard wizard--page">
        <div className="wizard__head">
          <div className="wizard__titleblock">
            <div>
              <h2 className="wizard__title">Validate NG911 output</h2>
              <p className="wizard__sub">
                Separate from transform - checks a finished .gdb / .gpkg layer the way a carrier would.
              </p>
            </div>
          </div>
          <button type="button" className="btn btn--icon" onClick={onClose} aria-label="Back to transform">
            <IconClose size={16} />
          </button>
        </div>

        <div className="wizard__body">
          <>
          {error && <p className="wizard__error" role="alert">{error}</p>}
          <div className="field">
            <label className="field__label" htmlFor="val-layer">Layer in the file</label>
            <select id="val-layer" className="field__input" value={layer}
              disabled={allLayers}
              onChange={(e) => setLayer(e.target.value)}>
              {layers.map((l) => (
                <option key={l.name} value={l.name}>{l.name} ({l.geometry})</option>
              ))}
            </select>
            <label className="field__check">
              <input type="checkbox" checked={allLayers}
                onChange={(e) => setAllLayers(e.target.checked)} />
              Check every NENA layer in the file (multi-layer delivery)
            </label>
          </div>
          <div className="field">
            <label className="field__label" htmlFor="val-path">Dataset file (.gdb folder or .gpkg)</label>
            <div className="field__pathrow">
              <input id="val-path" className="field__input" value={path}
                onChange={(e) => setPath(e.target.value)} placeholder="C:\\…\\SiteStructureAddressPoint.gpkg" />
              <button type="button" className="btn btn--ghost field__browse"
                onClick={() => setBrowseTarget('main')}>Browse…</button>
            </div>
          </div>
          {layer === 'SiteStructureAddressPoint' && (
            <div className="field">
              <label className="field__label" htmlFor="val-roads">
                Roads file for address-in-range check (optional)
              </label>
              <div className="field__pathrow">
                <input id="val-roads" className="field__input" value={roadsPath}
                  onChange={(e) => setPaths(e.target.value)} placeholder="RoadCenterLine .gdb / .gpkg" />
                <button type="button" className="btn btn--ghost field__browse"
                  onClick={() => setBrowseTarget('roads')}>Browse…</button>
              </div>
            </div>
          )}
          <button type="button" className="btn btn--primary" disabled={busy || !path.trim()}
            onClick={() => void runChecks()}>
            {busy
              ? progress
                ? `Checking ${progress.layer} (${progress.index}/${progress.total})…`
                : 'Checking…'
              : 'Run validation'}
          </button>

          <details className="wizard__help">
            <summary>What do these checks mean?</summary>
            <dl className="wizard__helpdl">
              {CHECK_HELP.map((entry) => (
                <div key={entry.title}>
                  <dt>{entry.title}</dt>
                  <dd>{entry.text}</dd>
                </div>
              ))}
            </dl>
          </details>

          {report && !allLayers && (
            <div className="wizard__actions">
              <button type="button" className="btn btn--outline" disabled={busy}
                onClick={() => setExportBrowse(true)}>
                Export flagged features…
              </button>
              {exportResult && (
                <span className="field__hint">
                  {exportResult.path
                    ? `Exported ${exportResult.rows} flagged row(s) to ${exportResult.path}`
                    : 'Nothing to export - no flaggable issues.'}
                </span>
              )}
            </div>
          )}

          {(layer === 'RoadCenterLine' || layer === 'SiteStructureAddressPoint') && (
            <>
              <div className="field">
                <label className="field__label" htmlFor="val-seg-layer">
                  Boundary checks: polygon file + layer (segmentation for roads; admin match + containment for points/roads)
                </label>
                <div className="field__pathrow">
                  <input id="val-seg-path" className="field__input" value={segPath}
                    onChange={(e) => setSegPath(e.target.value)} placeholder="A3Polygon / PsapPolygon .gdb / .gpkg" />
                  <button type="button" className="btn btn--ghost field__browse"
                    onClick={() => setBrowseTarget('seg')}>Browse…</button>
                </div>
                <div className="field__pathrow">
                  <select id="val-seg-layer" className="field__input" value={segLayer}
                    onChange={(e) => {
                      setSegLayer(e.target.value)
                      setSegKey(SEGMENTATION_KEYS[e.target.value] ?? 'NGUID')
                    }}>
                    {layers.filter((l) => l.geometry === 'POLYGON').map((l) => (
                      <option key={l.name} value={l.name}>{l.name}</option>
                    ))}
                  </select>
                  {layer === 'RoadCenterLine' && (
                    <input className="field__input" value={segKey}
                      onChange={(e) => setSegKey(e.target.value)}
                      aria-label="Boundary attribute column" placeholder="Boundary attribute (e.g. A3)" />
                  )}
                </div>
              </div>
              <div className="wizard__actions">
                {layer === 'RoadCenterLine' && (
                  <button type="button" className="btn btn--outline" disabled={busy || !path.trim() || !segPath.trim()}
                    onClick={() => void runSegmentation()}>
                    Check segmentation
                  </button>
                )}
                <button type="button" className="btn btn--outline" disabled={busy || !path.trim() || !segPath.trim()}
                  onClick={() => void runBoundary('admin')}>
                  Check admin match
                </button>
                <button type="button" className="btn btn--outline" disabled={busy || !path.trim() || !segPath.trim()}
                  onClick={() => void runBoundary('containment')}>
                  Check containment
                </button>
              </div>
            </>
          )}

          {report && (
            <>
              <p className="field__hint">
                {report.rows.toLocaleString()} rows · Critical:{' '}
                {report.summary.Critical} · Severe: {report.summary.Severe} · Warning:{' '}
                {report.summary.Warning}
              </p>
              <CheckTable checks={allChecks} />
            </>
          )}

          {layerReports.map((lr) => (
            <section key={lr.layer} className="wizard__report">
              <h3 className="wizard__reporttitle">{lr.layer}</h3>
              <p className="field__hint">
                {lr.report.rows.toLocaleString()} rows · Critical:{' '}
                {lr.report.summary.Critical} · Severe: {lr.report.summary.Severe} · Warning:{' '}
                {lr.report.summary.Warning}
              </p>
              <CheckTable checks={lr.report.checks} />
            </section>
          ))}
          </>
        </div>

        <div className="wizard__foot">
          <span className="wizard__footspacer" />
          <button type="button" className="btn btn--ghost" onClick={onClose}>Back to transform</button>
        </div>
      </div>

      {browseTarget && (
        <FileBrowser mode="open"
          extensions={['.gdb', '.gpkg', '.geojson']}
          onCancel={() => setBrowseTarget(null)}
          onSelect={(picked) => {
            if (browseTarget === 'roads') setPaths(picked)
            else if (browseTarget === 'seg') setSegPath(picked)
            else setPath(picked)
            setBrowseTarget(null)
          }} />
      )}
      {exportBrowse && (
        <FileBrowser mode="save"
          extensions={['.gpkg']}
          defaultName={`${layer}-issues.gpkg`}
          onCancel={() => setExportBrowse(false)}
          onSelect={(picked) => {
            setExportBrowse(false)
            void runExport(picked)
          }} />
      )}
    </div>
  )
}
