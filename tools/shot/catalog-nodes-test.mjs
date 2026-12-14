// Visual + interaction smoke test for the wave-2 node UI support.
//
//   bun run catalog-nodes-test.mjs [url]
//
// Confirms the new inspector editors and node icons render and work:
//   - Rename Fields shows a key/value row editor; "Add rename" appends a row
//   - Sort Rows shows a field + direction editor; direction toggles; add works
//   - a geospatial node (Buffer) is addable and renders a card with an icon
//   - the palette lists the new nodes without throwing

import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://127.0.0.1:5173/'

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

async function selectNode(name) {
  await page.locator('.react-flow__node').filter({ hasText: name }).first().click({ timeout: 3000 }).catch(() => {})
  await page.waitForTimeout(400)
}

// --- Rename Fields: object-map editor -----------------------------------
await addNode('Rename Fields')
await selectNode('Rename Fields')

const renameRowsBefore = await page.locator('.inspector .rows__row').count()
results.push(['rename editor shows rows', renameRowsBefore >= 1, `rows=${renameRowsBefore}`])

const arrowVisible = await page.locator('.inspector .rows__arrow').first().isVisible().catch(() => false)
results.push(['rename rows show a → arrow', arrowVisible, `arrow=${arrowVisible}`])

await page.locator('.inspector .rows__add').click().catch(() => {})
await page.waitForTimeout(200)
const renameRowsAfter = await page.locator('.inspector .rows__row').count()
results.push(['"Add rename" appends a row', renameRowsAfter === renameRowsBefore + 1, `rows=${renameRowsAfter}`])

// Type into the first row's two inputs.
const fromInput = page.locator('.inspector .rows__row input').nth(0)
const toInput = page.locator('.inspector .rows__row input').nth(1)
await fromInput.fill('OLD_NAME').catch(() => {})
await toInput.fill('NEW_NAME').catch(() => {})
await page.waitForTimeout(150)
const fromVal = await fromInput.inputValue().catch(() => '')
const toVal = await toInput.inputValue().catch(() => '')
results.push(['rename inputs accept text', fromVal === 'OLD_NAME' && toVal === 'NEW_NAME', `${fromVal}->${toVal}`])

await page.screenshot({ path: 'catalog-rename.png' })

// --- Sort Rows: object-list editor --------------------------------------
await addNode('Sort Rows')
await selectNode('Sort Rows')

const sortDir = page.locator('.inspector .rows__dir').first()
const sortDirVisible = await sortDir.isVisible().catch(() => false)
results.push(['sort editor shows a direction select', sortDirVisible, `visible=${sortDirVisible}`])

if (sortDirVisible) {
  await sortDir.selectOption('desc').catch(() => {})
  await page.waitForTimeout(120)
  const dirVal = await sortDir.inputValue().catch(() => '')
  results.push(['sort direction toggles', dirVal === 'desc', `dir=${dirVal}`])
}

const sortRowsBefore = await page.locator('.inspector .rows__row').count()
await page.locator('.inspector .rows__add').click().catch(() => {})
await page.waitForTimeout(150)
const sortRowsAfter = await page.locator('.inspector .rows__row').count()
results.push(['"Add sort key" appends a row', sortRowsAfter === sortRowsBefore + 1, `rows=${sortRowsAfter}`])

await page.locator('.inspector .rows__row input').first().fill('POP').catch(() => {})
await page.waitForTimeout(150)
await page.screenshot({ path: 'catalog-sort.png' })

// --- Geospatial node: icon + card ---------------------------------------
await addNode('Buffer')
const bufferCard = page.locator('.react-flow__node').filter({ hasText: 'Buffer' }).first()
const bufferVisible = await bufferCard.isVisible().catch(() => false)
const bufferSvg = await bufferCard.locator('svg').count().catch(() => 0)
results.push(['geospatial node (Buffer) renders', bufferVisible, `visible=${bufferVisible}`])
results.push(['node card carries an icon (svg)', bufferSvg > 0, `svgs=${bufferSvg}`])

// The node's category tint should be the geospatial colour, not none.
const cat = await bufferCard.locator('.pf-node').first().getAttribute('data-cat').catch(() => null)
results.push(['Buffer card is tagged geospatial', cat === 'geospatial', `data-cat=${cat}`])

await page.screenshot({ path: 'catalog-palette.png' })

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)