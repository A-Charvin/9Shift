// Verify the run panel surfaces ENGINE-side failures helpfully.
//
//   bun run run-failure-test.mjs [url]
//
// Builds a connected workflow the UI pre-check will accept (reader -> filter)
// but the engine will reject: a filter expression naming a field that does not
// exist. Asserts the run panel reports the failure, marks the node failed, and
// shows a readable reason (the engine's hint) rather than a raw traceback.

import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://localhost:5173/'
const FIXTURE = process.env.ADDRESSES_FIXTURE ?? 'fixtures/addresses.csv'

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
page.setDefaultTimeout(6000)
page.on('pageerror', (e) => console.error('PAGE ERROR:', e.message))
page.on('console', (m) => {
  if (m.type() === 'error') console.error('CONSOLE ERROR:', m.text())
})

await page.addInitScript(() => {
  localStorage.setItem('portage.theme', 'dark')
  localStorage.setItem('portage.palette', 'teal')
  localStorage.removeItem('portage.panels')
})

await page.goto(url, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.shell', { timeout: 10000 }).catch(() => {})
await page.waitForTimeout(800)

const results = []

async function addNode(name) {
  await page.locator('.btn--add').first().click().catch(() => {})
  await page.waitForTimeout(150)
  await page
    .locator('.palette-item', { hasText: name })
    .first()
    .click({ timeout: 3000 })
    .catch(() => {})
  await page.waitForTimeout(250)
}

await addNode('Read CSV')
await addNode('Filter Rows')

// Point the reader at the real fixture.
const reader = page.locator('.react-flow__node').filter({ hasText: 'Read CSV' }).first()
await reader.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(400)
await page
  .locator('.inspector .field__input')
  .first()
  .fill(FIXTURE)
  .catch(() => {})
await page.waitForTimeout(1000)

// Connect reader -> filter by dragging between their handles.
const outHandle = page.locator('.react-flow__node').filter({ hasText: 'Read CSV' }).locator('.source').first()
const inHandle = page.locator('.react-flow__node').filter({ hasText: 'Filter Rows' }).locator('.target').first()
await outHandle.dragTo(inHandle).catch((e) => console.error('connect drag failed:', e.message))
await page.waitForTimeout(600)
const edgeCount = await page.locator('.react-flow__edge').count()
results.push(['nodes are connected', edgeCount > 0, `edges=${edgeCount}`])

// A bad expression the UI accepts but the engine must reject.
const filterNode = page.locator('.react-flow__node').filter({ hasText: 'Filter Rows' }).first()
await filterNode.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(400)
const exprInput = page.locator('.inspector textarea, .inspector .field__input').first()
await exprInput.fill('NOT_A_FIELD = 1').catch(() => {})
await page.waitForTimeout(400)

// Run.
await page.locator('.topbar__run').first().click({ force: true }).catch(() => {})
await page.waitForTimeout(500)
const toast = await page.locator('.app-toast').first().textContent().catch(() => null)
if (toast) results.push(['pre-check did not block it', false, `blocked: ${toast}`])

// Wait for the run to finish.
await page.waitForSelector('.runnode', { timeout: 10000 }).catch(() => {})
await page.waitForTimeout(2500)

const runRows = await page.locator('.runnode').count()
results.push(['run panel shows node rows', runRows > 0, `rows=${runRows}`])

const failedRows = await page.locator('.runnode[data-status="failed"]').count()
results.push(['failed node is marked failed', failedRows > 0, `failed=${failedRows}`])

const panelText = (await page.locator('.runpanel').first().textContent().catch(() => '')) ?? ''
const hasHint = /did you mean|unknown|not found|no field|column|binder/i.test(panelText)
results.push(['user sees a readable reason', hasHint, hasHint ? 'yes' : `text=${panelText.slice(0, 200)}`])

const leaked = /Traceback|File "|line \d+, in /.test(panelText)
results.push(['no raw traceback leaked', !leaked, leaked ? 'LEAKED' : 'clean'])

await page.screenshot({ path: 'run-failure.png' })

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)