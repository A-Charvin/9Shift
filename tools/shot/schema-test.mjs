// Verify live schema propagation in the rendered UI.
//
//   bun run schema-test.mjs [url]
//
// Builds reader -> filter on the canvas, points the reader at the fixture CSV,
// then asserts:
//   - the reader card shows a field count once the engine infers its schema
//   - the outline row carries the same summary
//   - typing a typo'd field in the inspector surfaces the engine's hint
//   - fixing it clears the error
//   - the expression field offers field-name completions

import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://localhost:5173/'
const FIXTURE = process.env.ADDRESSES_FIXTURE ?? 'fixtures/addresses.csv'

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

await addNode('Read CSV')
await addNode('Filter Rows')

// Point the reader at the fixture so the engine can infer a real schema.
const reader = page.locator('.react-flow__node').filter({ hasText: 'Read CSV' }).first()
await reader.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(400)
await page.locator('.inspector .field__input').first().fill(FIXTURE).catch(() => {})

// Propagation is debounced; give it time to round-trip.
await page.waitForTimeout(2200)

const readerSummary = await page
  .locator('.react-flow__node')
  .filter({ hasText: 'Read CSV' })
  .locator('.pf-node__summary')
  .first()
  .textContent()
  .catch(() => null)
results.push([
  'reader card shows inferred fields',
  !!readerSummary && /\d+ fields?/.test(readerSummary ?? ''),
  `${readerSummary}`,
])

const outlineMeta = await page
  .locator('.outline__item')
  .filter({ hasText: 'Read CSV' })
  .locator('.outline__item-meta')
  .first()
  .textContent()
  .catch(() => null)
results.push([
  'outline row mirrors the summary',
  !!outlineMeta && /\d+ fields?/.test(outlineMeta ?? ''),
  `${outlineMeta}`,
])

// Connect reader -> filter so the filter has an input to work from.
const outHandle = page.locator('.react-flow__node').filter({ hasText: 'Read CSV' }).locator('.source').first()
const inHandle = page.locator('.react-flow__node').filter({ hasText: 'Filter Rows' }).locator('.target').first()
await outHandle.dragTo(inHandle).catch(() => {})
await page.waitForTimeout(1500)

// A typo'd field name: the engine should answer "Did you mean STATE?"
const filterNode = page.locator('.react-flow__node').filter({ hasText: 'Filter Rows' }).first()
await filterNode.click({ timeout: 3000 }).catch(() => {})
await page.waitForTimeout(500)

const expr = page.locator('.inspector textarea').first()
await expr.fill("STAE = 'MN'").catch(() => {})
await page.waitForTimeout(2200)

const status = await page.locator('.inspect-status').first().textContent().catch(() => null)
results.push([
  'engine hint reaches the inspector',
  !!status && /did you mean state/i.test(status ?? ''),
  `${status}`,
])

// `data-error` lives on the card element, not React Flow's wrapper div.
const cardError = await page.locator('.pf-node[data-error="true"]').count()
results.push(['failing node is flagged on the canvas', cardError > 0, `flagged=${cardError}`])

const flag = await page.locator('.pf-node__summary--error').first().textContent().catch(() => null)
results.push([
  'card carries the reason, not just a colour',
  !!flag && /did you mean state/i.test(flag ?? ''),
  `${flag}`,
])

// Completions: typing a partial field name should offer matches.
await expr.fill('STAT').catch(() => {})
await page.waitForTimeout(700)
const options = await page.locator('.expr__option').count()
results.push(['field completions are offered', options > 0, `options=${options}`])

if (options > 0) {
  await page.locator('.expr__option').first().click({ timeout: 3000 }).catch(() => {})
  await page.waitForTimeout(300)
  const completed = await expr.inputValue().catch(() => null)
  results.push([
    'accepting a completion fills the field name',
    !!completed && /^STATE/.test(completed ?? ''),
    `${completed}`,
  ])
}

// Fixing the expression clears the error.
await expr.fill("STATE = 'MN'").catch(() => {})
await page.waitForTimeout(2200)
const statusAfter = await page.locator('.inspect-status--error').count()
const flaggedAfter = await page.locator('.pf-node[data-error="true"]').count()
results.push([
  'fixing it clears the error everywhere',
  statusAfter === 0 && flaggedAfter === 0,
  `statusErrors=${statusAfter} flagged=${flaggedAfter}`,
])

await page.screenshot({ path: 'schema-propagated.png' })

let failed = 0
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}  (${detail})`)
}

await browser.close()
process.exit(failed === 0 ? 0 : 1)