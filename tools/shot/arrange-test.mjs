// Verify the canvas ergonomics fix in the rendered UI:
//   1. Dropping cards on top of each other no longer hides port handles.
//   2. Auto-arrange produces a graph with zero overlapping cards.
//   3. A graph that WAS overlapped becomes connectable after arranging.
//
//   bun run arrange-test.mjs [url]

import { chromium } from 'playwright'
import { dropNode, connect, FIXTURE } from './pipeline.mjs'

const url = process.argv[2] ?? 'http://localhost:5173/'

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

/** Report card rectangles and whether each port handle is actually reachable.
 *
 *  A handle outside the viewport returns null from elementFromPoint; that is not
 *  a defect, so off-screen handles are counted separately from genuinely
 *  covered ones. Measuring while fitView is still animating also produces false
 *  "covered" results, so callers wait for the viewport to settle first. */
const geometry = () =>
  page.evaluate(() => {
    const cards = [...document.querySelectorAll('.react-flow__node')].map((n) => {
      const r = n.getBoundingClientRect()
      return {
        label: n.querySelector('.pf-node__label')?.textContent,
        x: Math.round(r.x),
        y: Math.round(r.y),
        w: Math.round(r.width),
        h: Math.round(r.height),
      }
    })
    const overlaps = []
    for (let i = 0; i < cards.length; i += 1) {
      for (let j = i + 1; j < cards.length; j += 1) {
        const a = cards[i]
        const b = cards[j]
        const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)
        const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)
        if (ox > 0 && oy > 0) overlaps.push(`${a.label}/${b.label} ${ox}x${oy}`)
      }
    }
    const vw = window.innerWidth
    const vh = window.innerHeight
    let covered = 0
    let offscreen = 0
    for (const h of document.querySelectorAll('.portage-handle')) {
      const r = h.getBoundingClientRect()
      const cx = r.x + r.width / 2
      const cy = r.y + r.height / 2
      if (cx < 0 || cy < 0 || cx > vw || cy > vh) {
        offscreen += 1
        continue
      }
      const top = document.elementFromPoint(cx, cy)
      if (top !== h && !h.contains(top)) covered += 1
    }
    return { cards, overlaps, covered, offscreen }
  })

/** Wait for fitView's animation to finish before measuring geometry. */
const settle = async () => {
  await page.waitForTimeout(1400)
  let previous = null
  for (let i = 0; i < 12; i += 1) {
    const t = await page.evaluate(
      () => document.querySelector('.react-flow__viewport')?.style.transform ?? '',
    )
    if (t === previous) return
    previous = t
    await page.waitForTimeout(200)
  }
}

// --- 1. Drop four cards deliberately on top of each other ---------------
// Same spot for all four: the worst case a user can create.
await dropNode(page, 'Read CSV', 0.30, 0.20)
await dropNode(page, 'Filter Rows', 0.31, 0.21)
await dropNode(page, 'Create Field', 0.29, 0.19)
await dropNode(page, 'Write GeoPackage', 0.30, 0.20)
await settle()

const afterDrops = await geometry()
check('all four nodes were added', afterDrops.cards.length === 4, `nodes=${afterDrops.cards.length}`)
check(
  'dropping on an occupied spot still yields separate cards',
  afterDrops.overlaps.length === 0,
  afterDrops.overlaps.join('; ') || 'no overlaps',
)
check(
  'every port handle is reachable (none covered)',
  afterDrops.covered === 0,
  `covered=${afterDrops.covered}`,
)

// The point of the fix: handles are usable, so a connection actually lands.
await connect(page, 'Read CSV', 'Table', 'Filter Rows', 'Rows')
const edges = await page.locator('.react-flow__edge').count()
check('a connection succeeds on the crowded canvas', edges === 1, `edges=${edges}`)

// --- 2. Auto-arrange ----------------------------------------------------
const arrangeBtn = page.locator('.topbar__arrange')
check('auto-arrange button is present', (await arrangeBtn.count()) === 1, '')
check('auto-arrange is enabled with nodes present', await arrangeBtn.isEnabled(), '')

await arrangeBtn.click()
await settle()

const afterArrange = await geometry()
check(
  'auto-arrange leaves no overlapping cards',
  afterArrange.overlaps.length === 0,
  afterArrange.overlaps.join('; ') || 'no overlaps',
)
check(
  'auto-arrange leaves every handle reachable',
  afterArrange.covered === 0,
  `covered=${afterArrange.covered}`,
)
check(
  'auto-arrange fits the whole graph on screen',
  afterArrange.offscreen === 0,
  `off-screen handles=${afterArrange.offscreen}`,
)

// Columns should read left to right by dependency: Read CSV before Filter Rows.
const byLabel = new Map(afterArrange.cards.map((c) => [c.label, c]))
const reader = byLabel.get('Read CSV')
const filter = byLabel.get('Filter Rows')
check(
  'arranged graph flows left to right',
  !!reader && !!filter && filter.x > reader.x,
  reader && filter ? `read x=${reader.x}, filter x=${filter.x}` : 'missing cards',
)

// Every card should have a distinct x or y: no two stacked exactly.
const positions = new Set(afterArrange.cards.map((c) => `${c.x},${c.y}`))
check('no two cards share a position', positions.size === afterArrange.cards.length, `${positions.size} unique`)

await page.screenshot({ path: 'arrange.png', fullPage: true })

// --- 3. A bigger graph, arranged ---------------------------------------
await page.locator('[aria-label="Hide Inspector panel"]').click().catch(() => {})
await page.waitForTimeout(300)
await dropNode(page, 'Create Field', 0.5, 0.5)
await dropNode(page, 'Write GeoPackage', 0.5, 0.5)
await page.waitForTimeout(500)
await arrangeBtn.click()
await settle()

const bigger = await geometry()
check('six nodes all placed', bigger.cards.length === 6, `nodes=${bigger.cards.length}`)
check(
  'larger arranged graph has no overlaps',
  bigger.overlaps.length === 0,
  bigger.overlaps.join('; ') || 'no overlaps',
)
check('larger arranged graph covers no handles', bigger.covered === 0, `covered=${bigger.covered}`)

const columns = new Set(bigger.cards.map((c) => c.x))
check('graph arranges into columns', columns.size >= 2, `${columns.size} columns`)

await page.screenshot({ path: 'arrange-big.png', fullPage: true })
await browser.close()

let failed = 0
console.log('')
for (const [name, ok, detail] of results) {
  if (!ok) failed += 1
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`)
}
console.log(`\n${results.length - failed}/${results.length} passed`)
process.exit(failed === 0 ? 0 : 1)