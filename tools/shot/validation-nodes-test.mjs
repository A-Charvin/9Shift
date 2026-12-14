// Visual + interaction smoke test for the validation-gate nodes.
//
//   bun run validation-nodes-test.mjs [url]
//
// Confirms a validation node renders with its own category colour and icon, and
// that the inspector shows sensible controls for its params (a fields list, a
// domain value list, a case-sensitive checkbox, etc.).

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

// --- Require Fields: validation category + inspector --------------------
await addNode('Require Fields')
await selectNode('Require Fields')

const reqCard = page.locator('.react-flow__node').filter({ hasText: 'Require Fields' }).first()
const cat = await reqCard.locator('.pf-node').first().getAttribute('data-cat').catch(() => null)
results.push(['Require Fields is tagged validation', cat === 'validation', `data-cat=${cat}`])
const iconCount = await reqCard.locator('svg').count().catch(() => 0)
results.push(['validation card carries an icon', iconCount > 0, `svgs=${iconCount}`])

const fieldsInput = await page
  .locator('.inspector .field input[type="text"]')
  .first()
  .isVisible()
  .catch(() => false)
results.push(['inspector shows a fields input', fieldsInput, `visible=${fieldsInput}`])
const emptyCheckbox = await page
  .locator('.inspector .field--boolean input[type="checkbox"]')
  .count()
  .catch(() => 0)
results.push(['inspector shows the empty-string toggle', emptyCheckbox > 0, `boxes=${emptyCheckbox}`])

// --- Allowed Values: select control from the enum-free values list ------
await addNode('Allowed Values')
await selectNode('Allowed Values')
const avInputs = await page.locator('.inspector .field input[type="text"]').count().catch(() => 0)
results.push(['Allowed Values renders its params', avInputs >= 2, `inputs=${avInputs}`])

// --- Check Geometry: no params, but a validation card -------------------
await addNode('Check Geometry')
const cgCard = page.locator('.react-flow__node').filter({ hasText: 'Check Geometry' }).first()
const cgVisible = await cgCard.isVisible().catch(() => false)
results.push(['Check Geometry renders', cgVisible, `visible=${cgVisible}`])

await page.screenshot({ path: 'catalog-validation.png' })

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)