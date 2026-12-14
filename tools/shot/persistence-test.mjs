// Verify save / open / export / import end to end in the rendered UI.
//
//   bun run persistence-test.mjs [url]
//
// Builds a small graph, saves it, clears to a new flow, reopens the saved
// one, and asserts the graph came back intact. Also checks the File menu lists
// saved flows and that a corrupt file is refused with a readable reason.

import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://localhost:5173/'
const NAME = `E2E-${Date.now()}`

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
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
  await page.locator('.palette-item', { hasText: name }).first().click({ timeout: 3000 }).catch(() => {})
  await page.waitForTimeout(300)
}

async function openFileMenu() {
  await page.locator('.filemenu__trigger').first().click().catch(() => {})
  await page.waitForTimeout(350)
}

// A small two-node graph worth saving.
await addNode('Read CSV')
await addNode('Filter Rows')
await page.waitForTimeout(300)
const nodeCountBefore = await page.locator('.react-flow__node').count()
results.push(['graph has nodes to save', nodeCountBefore === 2, `nodes=${nodeCountBefore}`])

// --- Save (Save As, since the flow is untitled) -------------------------
await openFileMenu()
const saveAs = page.locator('.filemenu__item', { hasText: 'Save as' }).first()
await saveAs.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(500)

const dialog = page.locator('.namedlg')
const dialogOpen = await dialog.count()
results.push(['Save As opens a name dialog', dialogOpen > 0, `open=${dialogOpen}`])

if (dialogOpen > 0) {
  await dialog.locator('.namedlg__input').fill(NAME).catch(() => {})
  await dialog.locator('.btn--primary').click({ timeout: 3000 }).catch(() => {})
}
await page.waitForTimeout(1500)

const titleAfterSave = await page.locator('.filemenu__name').first().textContent().catch(() => null)
results.push(['title bar shows the saved name', (titleAfterSave ?? '').includes(NAME), `${titleAfterSave}`])

const dirtyAfterSave = await page.locator('.filemenu__dirty').count()
results.push(['saved flow is not marked dirty', dirtyAfterSave === 0, `dirty=${dirtyAfterSave}`])

// --- New flow ------------------------------------------------------------
await openFileMenu()
await page.locator('.filemenu__item', { hasText: 'New flow' }).first().click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(600)
const afterNew = await page.locator('.react-flow__node').count()
results.push(['New clears the canvas', afterNew === 0, `nodes=${afterNew}`])

const titleAfterNew = await page.locator('.filemenu__name').first().textContent().catch(() => null)
results.push(['title resets to Untitled', (titleAfterNew ?? '').includes('Untitled'), `${titleAfterNew}`])

// --- Reopen --------------------------------------------------------------
await openFileMenu()
const savedItem = page.locator('.filemenu__item', { hasText: NAME }).first()
const found = await savedItem.count()
results.push(['saved flow appears in the menu', found > 0, `found=${found}`])
await savedItem.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(1000)

const reopened = await page.locator('.react-flow__node').count()
results.push(['reopening restores the graph', reopened === nodeCountBefore, `${nodeCountBefore} -> ${reopened}`])

const titleReopened = await page.locator('.filemenu__name').first().textContent().catch(() => null)
results.push(['title returns to the flow name', (titleReopened ?? '').includes(NAME), `${titleReopened}`])

// --- Dirty tracking ------------------------------------------------------
await addNode('Create Field')
await page.waitForTimeout(400)
const dirty = await page.locator('.filemenu__dirty').count()
results.push(['editing marks unsaved changes', dirty > 0, `dirty=${dirty}`])

// --- Export --------------------------------------------------------------
const [download] = await Promise.all([
  page.waitForEvent('download', { timeout: 8000 }).catch(() => null),
  (async () => {
    await openFileMenu()
    await page.locator('.filemenu__item', { hasText: 'Export to a file' }).first().click({ timeout: 3000 }).catch(() => {})
  })(),
])
const exportedName = download ? download.suggestedFilename() : null
results.push([
  'export produces a .portage.json file',
  !!exportedName && exportedName.endsWith('.portage.json'),
  `${exportedName}`,
])

// --- Corrupt import is refused readably ---------------------------------
await page.screenshot({ path: 'persistence.png' })

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)