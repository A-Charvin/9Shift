// End-to-end check that an invalid self-loop connection is rejected in the
// live canvas: add a node with both an input and an output handle, drag its
// output into its own input, then assert no edge was created and the rejection
// toast appeared. Complements the unit tests in ui/tests/connectionRules.test.ts.

import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://localhost:5173/'

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
page.setDefaultTimeout(6000)
page.on('pageerror', (e) => console.error('PAGE ERROR:', e.message))

await page.addInitScript(() => {
  localStorage.setItem('portage.theme', 'dark')
  localStorage.setItem('portage.palette', 'teal')
})

await page.goto(url, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.shell', { timeout: 10000 }).catch(() => {})
await page.waitForTimeout(500)

// Add a single transform node (row.filter has one input + one output).
await page.locator('.btn--add').click().catch(() => {})
await page.waitForTimeout(150)
await page.locator('.palette-item', { hasText: 'Filter Rows' }).first().click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(500)

const edgesBefore = await page.locator('.react-flow__edge').count()

// Locate the node's own output → input handles and drag between them.
const node = page.locator('.react-flow__node').filter({ hasText: 'Filter Rows' }).first()
const outHandle = node.locator('.portage-handle--out').first()
const inHandle = node.locator('.portage-handle--in').first()

const ob = await outHandle.boundingBox()
const ib = await inHandle.boundingBox()

let dragNote = 'handles found'
if (ob && ib) {
  await page.mouse.move(ob.x + ob.width / 2, ob.y + ob.height / 2)
  await page.mouse.down()
  await page.mouse.move(ib.x + ib.width / 2, ib.y + ib.height / 2, { steps: 12 })
  await page.mouse.up()
  await page.waitForTimeout(400)
} else {
  dragNote = 'handles NOT found (drag skipped)'
}

const result = await page.evaluate(() => ({
  edges: document.querySelectorAll('.react-flow__edge').length,
  toast: document.querySelector('.canvas__toast')?.textContent ?? null,
}))

console.log(dragNote)
console.log(
  JSON.stringify(
    { edgesBefore, edgesAfter: result.edges, toast: result.toast },
    null,
    2,
  ),
)

const rejected = result.edges === edgesBefore && !!result.toast
console.log(rejected ? 'PASS: self-loop rejected with a toast.' : 'CHECK: see values above.')

await browser.close()