// Full end-to-end: build a graph in the UI, run it, then verify the GeoPackage
// it produced on disk actually contains what was asked for.
//
//   bun run e2e-verify.mjs [url]
//
// This is the "does the visual test CSV pass through the nodes and get an
// output as desired" check. It drives only the real interface - palette drags,
// inspector fields, pointer drags between port handles, the Run button - and then
// opens the written .gpkg with DuckDB to confirm rows, the derived field, and the
// CRS. A green result means the whole path works, not just the UI shell.

import { existsSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { execFileSync } from 'node:child_process'
import { chromium } from 'playwright'
import { buildPipeline, executeRun, prepareOutput, GPKG_OUT } from './pipeline.mjs'

// `uv` may not be on PATH on every machine; UV_PATH overrides it.
const UV =
  process.env.UV_PATH && existsSync(process.env.UV_PATH) ? process.env.UV_PATH : 'uv'

const url = process.argv[2] ?? 'http://localhost:5173/'
prepareOutput()

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
page.setDefaultTimeout(8000)
page.on('pageerror', (e) => console.error('PAGE ERROR:', e.message))

await page.addInitScript(() => {
  localStorage.setItem('portage.theme', 'dark')
  localStorage.setItem('portage.palette', 'teal')
  localStorage.removeItem('portage.panels')
})

await page.goto(url, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.shell', { timeout: 10000 }).catch(() => {})
await page.waitForTimeout(800)

const results = []
const check = (name, ok, detail) => results.push([name, ok, detail])

// --- Build and run -------------------------------------------------------
await buildPipeline(page)
await page.waitForTimeout(400)

const nodeCount = await page.locator('.react-flow__node').count()
const edgeCount = await page.locator('.react-flow__edge').count()
check('four nodes on the canvas', nodeCount === 4, `nodes=${nodeCount}`)
check('three connections wired', edgeCount === 3, `edges=${edgeCount}`)

// Schema propagation should have filled in field badges before we ever run.
const summaries = await page.locator('.pf-node__summary').allTextContents()
check(
  'live schema shows field counts before running',
  summaries.some((s) => /\d+ fields?/.test(s)),
  JSON.stringify(summaries),
)

await executeRun(page, 'e2e-verify.png')

const statuses = await page.locator('.runnode').evaluateAll((els) =>
  els.map((e) => ({ name: e.querySelector('.runnode__name')?.textContent, s: e.getAttribute('data-status') })),
)
check('every node ran', statuses.length === 4 && statuses.every((s) => s.s === 'ran'), JSON.stringify(statuses))

const headline = (await page.locator('.runpill').first().textContent().catch(() => null)) ?? ''
check('headline reports success, not failure', /ran/i.test(headline) && !/fail/i.test(headline), headline.trim())

// Results preview should show the sink's rows.
const previewRows = await page.locator('.preview__table tbody tr').count()
check('results preview shows rows', previewRows > 0, `rows=${previewRows}`)

const geomCells = await page.locator('.preview__table tbody tr td').allTextContents()
check(
  'geometry renders as the word Geometry, never WKB bytes',
  geomCells.includes('Geometry') && !geomCells.some((c) => /^[0-9A-F]{40,}$/.test(c.trim())),
  `${geomCells.filter((c) => c === 'Geometry').length} Geometry cells`,
)

await page.screenshot({ path: 'e2e-verify.png', fullPage: true })
await browser.close()

// --- Verify the artifact on disk -----------------------------------------
const pyScript = `
import duckdb, json
con = duckdb.connect()
con.sql("INSTALL spatial"); con.sql("LOAD spatial")
src = "ST_Read('${GPKG_OUT}')"
d = con.sql(f"DESCRIBE SELECT * FROM {src}").fetchall()
cols = {r[0]: r[1] for r in d}
rows = con.sql(f"SELECT COUNT(*) FROM {src}").fetchall()[0][0]
geom = [(r[0], r[1]) for r in d if r[1].startswith('GEOMETRY')]
# The DESCRIBE type carries the EPSG, e.g. GEOMETRY('EPSG:4326'). Split it out
# rather than pulling in a regex.
crs = None
if geom:
    for part in geom[0][1].replace(chr(39), ' ').split(':'):
        digits = ''.join(ch for ch in part if ch.isdigit())
        if digits:
            crs = int(digits)
            break
sample = con.sql(f"SELECT HOUSE_NUM, STREET_NAME, LABEL FROM {src} LIMIT 3").fetchall()
print(json.dumps({"cols": cols, "rows": rows, "geom": [g[0] for g in geom], "crs": crs, "sample": sample}))
`
let disk = null
try {
  const out = execFileSync(UV, ['run', 'python', '-c', pyScript], {
    cwd: 'F:/ArcGISProjects/Portage',
    encoding: 'utf8',
    timeout: 120000,
  })
  disk = JSON.parse(out.trim().split('\n').pop() ?? '')
} catch (err) {
  console.error('DUCKDB CHECK FAILED:', err.message)
}

if (disk) {
  check('GeoPackage was written to disk', true, GPKG_OUT)
  // The driver's filter sets emit_failed: true, so 8 rows pass and 2 are routed
  // to the failed port rather than dropped: 8 is the correct sink count.
  check('filter kept the right rows (10 -> 8 pass, 2 failed)', disk.rows === 8, `rows=${disk.rows}`)
  check(
    'Create Field added its column',
    Object.keys(disk.cols).includes('LABEL'),
    Object.keys(disk.cols).join(','),
  )
  check('geometry column present', disk.geom.length === 1, JSON.stringify(disk.geom))
  check('CRS preserved (EPSG:4326 in, no reprojection asked)', disk.crs === 4326, `crs=${disk.crs}`)
  check(
    'rows carry real derived values',
    Array.isArray(disk.sample) && disk.sample.length > 0 && disk.sample[0][2],
    JSON.stringify(disk.sample),
  )
} else {
  check('GeoPackage was written to disk', false, 'no file or unreadable')
}

let failed = 0
console.log('')
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}
console.log(`\n${results.length - failed}/${results.length} passed`)
process.exit(failed === 0 ? 0 : 1)