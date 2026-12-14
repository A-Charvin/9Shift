// Verify the outline's "add node" button actually opens the Add-node palette.
//
//   bun run outline-add-test.mjs [url]
//
// This is the affordance that broke when the outline was converted to a
// dockable/floatable panel (the onOpenPalette prop and IconPlus import were
// dropped mid-edit). Typecheck passing is not enough: this asserts the button
// exists, is clickable, and opens the searchable palette.

import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://localhost:5173/'

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
page.setDefaultTimeout(5000)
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
await page.waitForTimeout(700)

const results = []

// 1. The add button is present in the outline header.
const addBtn = page.locator('.outline__add').first()
const present = await addBtn.count()
results.push(['outline add button present', present > 0, `count=${present}`])

// 2. Clicking it opens the palette.
await addBtn.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(400)
const popover = await page.locator('.addmenu__popover').count()
results.push(['click opens the palette', popover > 0, `popover=${popover}`])

// 3. The palette is searchable and lists real nodes.
const items = await page.locator('.palette-item').count()
results.push(['palette lists nodes', items > 0, `items=${items}`])

const search = page.locator('.addmenu__search input, .addmenu__search textarea').first()
if (await search.count()) {
  await search.fill('csv')
  await page.waitForTimeout(250)
  const filtered = await page.locator('.palette-item').count()
  results.push(['search filters the list', filtered >= 1 && filtered < items, `${filtered}/${items}`])
}

// 4. Clicking an item adds a node (the button's whole purpose).
await page.keyboard.press('Escape').catch(() => {})
await page.waitForTimeout(200)
await page.locator('.outline__add').first().click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(300)
const before = await page.locator('.react-flow__node').count()
await page.locator('.palette-item', { hasText: 'Read CSV' }).first().click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(500)
const after = await page.locator('.react-flow__node').count()
results.push(['adding a node works', after === before + 1, `${before} -> ${after}`])

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)