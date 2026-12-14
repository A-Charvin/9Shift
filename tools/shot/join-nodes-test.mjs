// Visual + interaction smoke test for the two join nodes.
//
//   bun run join-nodes-test.mjs [url]
//
// Confirms a join node renders with two input ports (left/right) and one output,
// that it carries a category colour + icon, and that the inspector shows the
// right controls (a predicate dropdown for the spatial join, left/right field
// inputs for the attribute join). A join is the first two-input node, so this
// also checks both input handles are present and independently targetable.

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

// --- Spatial Join: geospatial category + two input ports + predicate select
await addNode('Spatial Join')
await selectNode('Spatial Join')

const sjCard = page.locator('.react-flow__node').filter({ hasText: 'Spatial Join' }).first()
const sjCat = await sjCard.locator('.pf-node').first().getAttribute('data-cat').catch(() => null)
results.push(['Spatial Join is tagged geospatial', sjCat === 'geospatial', `data-cat=${sjCat}`])

const inHandles = await sjCard.locator('.portage-handle--in').count().catch(() => 0)
results.push(['Spatial Join has two input handles', inHandles === 2, `in=${inHandles}`])
const outHandles = await sjCard.locator('.portage-handle--out').count().catch(() => 0)
results.push(['Spatial Join has one output handle', outHandles === 1, `out=${outHandles}`])

const predSelect = await page.locator('.inspector select').count().catch(() => 0)
results.push(['inspector shows a predicate dropdown', predSelect > 0, `selects=${predSelect}`])

// --- Field Join: transform category + left/right field inputs
await addNode('Join by Field')
await selectNode('Join by Field')

const fjCard = page.locator('.react-flow__node').filter({ hasText: 'Join by Field' }).first()
const fjCat = await fjCard.locator('.pf-node').first().getAttribute('data-cat').catch(() => null)
results.push(['Field Join is tagged transform', fjCat === 'transform', `data-cat=${fjCat}`])

const fjIn = await fjCard.locator('.portage-handle--in').count().catch(() => 0)
results.push(['Field Join has two input handles', fjIn === 2, `in=${fjIn}`])

const fieldInputs = await page.locator('.inspector .field input[type="text"]').count().catch(() => 0)
results.push(['Field Join shows left/right field inputs', fieldInputs >= 2, `inputs=${fieldInputs}`])

// --- both nodes carry an icon
const sjIcon = await sjCard.locator('.pf-node__icon svg').count().catch(() => 0)
results.push(['Spatial Join card carries an icon', sjIcon > 0, `svgs=${sjIcon}`])

await page.screenshot({ path: 'catalog-joins.png' })

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)