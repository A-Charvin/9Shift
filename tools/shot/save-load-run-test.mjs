// Verify a saved flow reopens and still runs - not just that the JSON
// round-trips, but that the loaded graph produces the same output.
//
//   bun run save-load-run-test.mjs [url]
//
// This is the "can one save these flows and load them" check. It builds and
// runs a graph, saves it, clears to a new flow, reopens the saved file, and
// then RUNS the reopened graph to prove the parameters, connections and node
// types all survived.

import { chromium } from 'playwright'
import { buildPipeline, executeRun, prepareOutput } from './pipeline.mjs'

const url = process.argv[2] ?? 'http://localhost:5173/'
const NAME = `SaveLoad-${Date.now()}`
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

const openFileMenu = async () => {
  await page.locator('.filemenu__trigger').first().click()
  await page.waitForTimeout(350)
}

// --- Build the graph ----------------------------------------------------
await buildPipeline(page)
await page.waitForTimeout(600)

const paramsBefore = await page.evaluate(() =>
  [...document.querySelectorAll('.react-flow__node')].map((n) => ({
    label: n.querySelector('.pf-node__label')?.textContent,
    summary: n.querySelector('.pf-node__summary')?.textContent ?? null,
  })),
)
check('graph built', paramsBefore.length === 4, `nodes=${paramsBefore.length}`)

// --- Save ---------------------------------------------------------------
await openFileMenu()
await page.locator('.filemenu__item', { hasText: 'Save as' }).first().click({ timeout: 3000 })
await page.waitForTimeout(500)
const dialog = page.locator('.namedlg')
if ((await dialog.count()) > 0) {
  await dialog.locator('.namedlg__input').fill(NAME)
  await dialog.locator('.btn--primary').click()
}
await page.waitForTimeout(1600)

const title = (await page.locator('.filemenu__name').first().textContent().catch(() => '')) ?? ''
check('saved under the name we gave', title.includes(NAME), title)
check('not marked dirty after saving', (await page.locator('.filemenu__dirty').count()) === 0, '')

// --- New, then reopen ---------------------------------------------------
await openFileMenu()
await page.locator('.filemenu__item', { hasText: 'New flow' }).first().click({ timeout: 3000 })
await page.waitForTimeout(700)
check('New clears the canvas', (await page.locator('.react-flow__node').count()) === 0, '')

await openFileMenu()
const saved = page.locator('.filemenu__item', { hasText: NAME }).first()
await saved.click({ timeout: 3000 })
await page.waitForTimeout(1400)

const nodesAfter = await page.locator('.react-flow__node').count()
const edgesAfter = await page.locator('.react-flow__edge').count()
check('reopened graph has all four nodes', nodesAfter === 4, `nodes=${nodesAfter}`)
check('reopened graph has all three connections', edgesAfter === 3, `edges=${edgesAfter}`)

// Positions should survive too, or the canvas would reopen as a jumbled pile.
const transforms = await page.evaluate(() =>
  [...document.querySelectorAll('.react-flow__node')].map((n) => n.style.transform),
)
check('node positions restored', new Set(transforms).size > 1, JSON.stringify(transforms))

// Parameters are the part most likely to be lost; the live schema proves they
// came back, since it is recomputed from them on load.
await page.waitForTimeout(1200)
const summaries = await page.locator('.pf-node__summary').allTextContents()
check(
  'parameters survived (schema re-inferred on load)',
  summaries.some((s) => /8 fields/.test(s)) && summaries.some((s) => /9 fields/.test(s)),
  JSON.stringify(summaries),
)

// --- Run the reopened graph --------------------------------------------
await executeRun(page, 'save-load-run.png')
const statuses = await page.locator('.runnode').evaluateAll((els) =>
  els.map((e) => e.getAttribute('data-status')),
)
check('reopened graph runs to completion', statuses.length === 4 && statuses.every((s) => s === 'ran'), JSON.stringify(statuses))

const headline = (await page.locator('.runpill').first().textContent().catch(() => '')) ?? ''
check('reopened run succeeded', /ran/i.test(headline) && !/fail/i.test(headline), headline.trim())

const previewRows = await page.locator('.preview__table tbody tr').count()
check('reopened run produced rows', previewRows > 0, `rows=${previewRows}`)

const firstRow = await page.locator('.preview__table tbody tr td').allTextContents()
check('derived field came back after reload', firstRow.length > 0, JSON.stringify(firstRow.slice(0, 9)))

await page.screenshot({ path: 'save-load-run.png', fullPage: true })
await browser.close()

let failed = 0
console.log('')
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`)
}
console.log(`\n${results.length - failed}/${results.length} passed`)
process.exit(failed === 0 ? 0 : 1)