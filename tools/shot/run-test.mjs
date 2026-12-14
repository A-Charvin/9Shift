// Live end-to-end assertions for Phase 4d: run + results + panel system.
//
//   bun run run-test.mjs
//
// Drives the real UI at http://localhost:5173 (backend on :8000): builds the
// demo pipeline through palette drops / inspector fields / handle drags, runs
// it, checks the verbose log and data preview, and exercises every panel
// transition. Exits non-zero if any check fails.

import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { buildPipeline, executeRun, prepareOutput } from './pipeline.mjs'

const URL = process.argv[2] ?? 'http://localhost:5173/'
prepareOutput()

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
page.setDefaultTimeout(8000)
page.on('pageerror', (e) => console.error('PAGE ERROR:', e.message))
const httpErrors = []
page.on('response', (r) => {
  if (r.status() >= 400) httpErrors.push(`${r.status()} ${r.url()}`)
})

await page.addInitScript(() => {
  localStorage.setItem('portage.theme', 'dark')
  localStorage.setItem('portage.palette', 'teal')
  localStorage.removeItem('portage.panels')
})
await page.goto(URL, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.shell')

const failures = []
async function check(label, fn) {
  try {
    await fn()
    console.log(`PASS  ${label}`)
  } catch (error) {
    failures.push({ label, error })
    console.error(`FAIL  ${label}\n      ${error.message}`)
  }
}

const read = (fn) => page.evaluate(fn)
const viewportTransform = () =>
  read(() => document.querySelector('.react-flow__viewport')?.style.transform ?? '')
const runRows = () =>
  read(() =>
    [...document.querySelectorAll('.runnode')].map((el) => ({
      name: el.querySelector('.runnode__name')?.textContent?.trim() ?? '',
      status: el.getAttribute('data-status'),
      meta: el.querySelector('.runnode__meta')?.textContent?.trim() ?? '',
    })),
  )
const previewState = () =>
  read(() => ({
    headers: [...document.querySelectorAll('.preview__table thead th')].map((th) =>
      th.textContent?.trim(),
    ),
    rows: [...document.querySelectorAll('.preview__table tbody tr')].map((tr) =>
      [...tr.querySelectorAll('td')].map((td) => td.textContent?.trim()),
    ),
    caption: document.querySelector('.preview__caption')?.textContent?.trim() ?? '',
    tabs: [...document.querySelectorAll('.preview__tab')].map((el) => el.textContent?.trim()),
  }))
const panelModes = () =>
  read(() =>
    [...document.querySelectorAll('.panelmenu__row')].map((row) => ({
      name: row.querySelector('.panelmenu__name')?.textContent?.trim() ?? '',
      mode: row.querySelector('.panelmenu__mode')?.textContent?.trim() ?? '',
      action: row.querySelector('.panelmenu__btn')?.textContent?.trim() ?? '',
    })),
  )
async function openPanelsMenu() {
  if ((await page.locator('.panelmenu .btn--add').getAttribute('aria-expanded')) !== 'true') {
    await page.locator('.panelmenu .btn--add').click()
  }
  await page.waitForTimeout(200)
}
async function closePanelsMenu() {
  await page.keyboard.press('Escape')
  await page.waitForTimeout(150)
}
async function panelRow(name) {
  return page.locator('.panelmenu__row', { hasText: name })
}
async function dragRunTitle(dx, dy) {
  const title = page.locator('.floatpanel .panelhead__title', { hasText: 'Run' })
  const box = await title.boundingBox()
  assert.ok(box, 'floating run title should be visible')
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width / 2 + dx, box.y + box.height / 2 + dy, { steps: 8 })
  await page.mouse.up()
  await page.waitForTimeout(300)
}

await check('the Run panel stays hidden until a run starts', async () => {
  assert.equal(await page.locator('.runpanel').count(), 0)
})

await check('the inspector is dismissed for wiring and stays dismissed', async () => {
  await page.locator('[aria-label="Hide Inspector panel"]').click()
  await page.waitForTimeout(300)
  assert.equal(await page.locator('.inspector').count(), 0)
})

await check('click-added nodes land in free slots without overlapping', async () => {
  const addBtn = page.locator('.addmenu .btn--add')
  for (let i = 0; i < 3; i += 1) {
    if ((await addBtn.getAttribute('aria-expanded')) !== 'true') await addBtn.click()
    await page.locator('.palette-item', { hasText: 'Read CSV' }).first().click()
    await page.waitForTimeout(250)
  }
  const boxes = await read(() =>
    [...document.querySelectorAll('.react-flow__node')].map((el) => {
      const r = el.getBoundingClientRect()
      return {
        x: Math.round(r.x),
        y: Math.round(r.y),
        w: Math.round(r.width),
        h: Math.round(r.height),
      }
    }),
  )
  assert.equal(boxes.length, 3)
  for (let i = 0; i < boxes.length; i += 1) {
    for (let j = i + 1; j < boxes.length; j += 1) {
      const a = boxes[i]
      const b = boxes[j]
      const hit =
        a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
      assert.ok(!hit, `click-added cards ${i} and ${j} overlap: ${JSON.stringify([a, b])}`)
    }
  }
  assert.match(await viewportTransform(), /scale\(1\)$/, 'click-adds must not re-fit the canvas')

  // Clean up so the pipeline check starts from an empty canvas.
  for (let i = 0; i < 3; i += 1) {
    await page.locator('.react-flow__node').first().click()
    await page.keyboard.press('Backspace')
    await page.waitForTimeout(250)
  }
  assert.equal(await page.locator('.react-flow__node').count(), 0, 'nodes were removed')
  await page.locator('[aria-label="Hide Inspector panel"]').click()
  await page.waitForTimeout(300)
})

await check('placing nodes keeps a stable 1:1 canvas zoom', async () => {
  await buildPipeline(page)
  const t = await viewportTransform()
  assert.match(t, /scale\(1\)$/, `canvas zoom should stay at 1, got ${t}`)
})

await check('four nodes and three named-port edges were created', async () => {
  assert.equal(await page.locator('.react-flow__node').count(), 4)
  assert.equal(await page.locator('.react-flow__edge').count(), 3)
  assert.equal(await page.locator('.app-toast').count(), 0, 'no connection errors')
})

await check('Run reveals the results panel and finishes every node', async () => {
  await executeRun(page)
  assert.equal(await page.locator('.runpanel').count(), 1)
  const rows = await runRows()
  assert.equal(rows.length, 4)
  assert.deepEqual(
    rows.map((r) => r.status),
    ['ran', 'ran', 'ran', 'ran'],
  )
})

await check('the log reports row counts and timings per node', async () => {
  const rows = await runRows()
  const byName = Object.fromEntries(rows.map((r) => [r.name, r]))
  assert.match(byName['Read CSV'].meta, /^10 rows/)
  assert.match(byName['Filter Rows'].meta, /passed 8/)
  assert.match(byName['Filter Rows'].meta, /failed 2/)
  assert.match(byName['Create Field'].meta, /^8 rows/)
  assert.match(byName['Write GeoPackage'].meta, /^8 rows/)
  for (const row of rows) assert.match(row.meta, /\d+(\.\d+)? (ms|s)$/, row.meta)
  const summary = await read(() =>
    [...document.querySelectorAll('.runsummary__chip')].map((el) => el.textContent?.trim()),
  )
  assert.ok(summary.includes('4 ran'))
})

await check('the header headline summarizes the run', async () => {
  const headline = await read(
    () => document.querySelector('.runpanel .runpill')?.textContent?.trim() ?? '',
  )
  assert.match(headline, /^4 ran in /)
})

await check('full inputs reject a second edge with a visible reason', async () => {
  // Read CSV.out → Write GeoPackage.in: the writer input already has an edge,
  // and Read CSV is upstream so this is not caught as a cycle first.
  const source = page
    .locator('.react-flow__node', { hasText: 'Read CSV' })
    .first()
    .locator('.portage-handle--out[title="Table"]')
  const target = page
    .locator('.react-flow__node', { hasText: 'Write GeoPackage' })
    .first()
    .locator('.portage-handle--in[title="Rows"]')
  const a = await source.boundingBox()
  const b = await target.boundingBox()
  assert.ok(a && b)
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2)
  await page.mouse.down()
  await page.mouse.move(a.x + a.width / 2 + 24, a.y + a.height / 2, { steps: 4 })
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 12 })
  await page.mouse.up()
  await page.waitForTimeout(400)
  const toast = await read(
    () => document.querySelector('.app-toast')?.textContent?.trim() ?? '',
  )
  assert.match(toast, /input already has a connection/i)
  assert.equal(await page.locator('.react-flow__edge').count(), 3, 'no extra edge was added')
  await page.locator('.app-toast__close').click()
  await page.waitForTimeout(250)
  assert.equal(await page.locator('.app-toast').count(), 0)
})

await check('the default preview shows the sink output with friendly geometry', async () => {
  const preview = await previewState()
  assert.equal(preview.caption, '8 rows')
  assert.equal(preview.rows.length, 8)
  assert.ok(preview.headers.includes('LABEL'))
  assert.ok(preview.headers.includes('geometry'))
  const geoIndex = preview.headers.indexOf('geometry')
  const geoValues = preview.rows.map((row) => row[geoIndex])
  assert.ok(geoValues.includes('Geometry'), 'geometry renders as a friendly label')
  assert.ok(
    geoValues.every((value) => value === 'Geometry' || value === '-'),
    `geometry cells: ${JSON.stringify(geoValues)}`,
  )
  assert.ok(!geoValues.some((value) => /bytes>/.test(value)), 'no raw byte counts')
  const labelIndex = preview.headers.indexOf('LABEL')
  assert.equal(preview.rows[0][labelIndex], '200 Main St')
})

await check('a filter row exposes both output ports and switches previews', async () => {
  await page.locator('.runnode', { hasText: 'Filter Rows' }).click()
  await page.waitForTimeout(500)
  const tabs = await read(() =>
    [...document.querySelectorAll('.preview__tab')].map((el) => el.textContent?.trim()),
  )
  assert.deepEqual(tabs, ['passed 8', 'failed 2'])
  await page.locator('.preview__tab', { hasText: 'failed' }).click()
  await page.waitForTimeout(500)
  const failed = await previewState()
  assert.equal(failed.caption, '2 rows')
  assert.equal(failed.rows.length, 2)
  await page.locator('.preview__tab', { hasText: 'passed' }).click()
  await page.waitForTimeout(400)
  await page.screenshot({ path: 'shot-run-ports.png' })
})

await check('selecting a step reopens the inspector for that node', async () => {
  assert.equal(await page.locator('.inspector').count(), 1)
  const name = await read(
    () => document.querySelector('.inspector__name')?.textContent?.trim() ?? '',
  )
  assert.equal(name, 'Filter Rows')
})

await check('the Panels menu reports every panel as docked', async () => {
  await openPanelsMenu()
  const modes = await panelModes()
  assert.deepEqual(
    modes.map((m) => m.name),
    ['Workflow', 'Inspector', 'Run'],
  )
  assert.deepEqual(
    modes.map((m) => m.mode),
    ['Docked', 'Docked', 'Docked'],
  )
})

await check('hiding and showing the inspector from the menu works', async () => {
  await (await panelRow('Inspector')).locator('.panelmenu__btn', { hasText: 'Hide' }).click()
  await page.waitForTimeout(350)
  assert.equal(await page.locator('.inspector').count(), 0)
  await openPanelsMenu()
  const row = await panelRow('Inspector')
  assert.equal((await row.locator('.panelmenu__mode').textContent())?.trim(), 'Hidden')
  await row.locator('.panelmenu__btn', { hasText: 'Show' }).click()
  await page.waitForTimeout(350)
  assert.equal(await page.locator('.inspector').count(), 1)
  await closePanelsMenu()
})

await check('the Run panel can float, drag, and dock again', async () => {
  await page.locator('[aria-label="Float Run panel"]').click()
  await page.waitForTimeout(400)
  assert.equal(await page.locator('.floatpanel .runpanel').count(), 1)
  const before = await page.locator('.floatpanel').boundingBox()
  assert.ok(before, 'floating panel needs a box')
  assert.ok(before.x >= 0 && before.y >= 0, 'floating panel starts on screen')
  await dragRunTitle(-120, 30)
  const after = await page.locator('.floatpanel').boundingBox()
  assert.ok(after, 'floating panel still rendered')
  assert.ok(Math.abs(after.x - before.x + 120) < 4, `x moved by ${after.x - before.x}`)
  assert.ok(Math.abs(after.y - before.y - 30) < 4, `y moved by ${after.y - before.y}`)
  assert.ok(after.x + after.width <= 1280 && after.y + after.height <= 800)
  const stored = await read(() => JSON.parse(localStorage.getItem('portage.panels') ?? 'null'))
  assert.equal(stored.run.mode, 'floating')
  await page.locator('[aria-label="Dock Run panel"]').click()
  await page.waitForTimeout(400)
  assert.equal(await page.locator('.floatpanel').count(), 0)
  assert.equal(await page.locator('.dock .runpanel').count(), 1)
})

await check('the workflow outline can be hidden and brought back', async () => {
  await page.locator('[aria-label="Hide Workflow panel"]').click()
  await page.waitForTimeout(350)
  assert.equal(await page.locator('.outline').count(), 0)
  await openPanelsMenu()
  const row = await panelRow('Workflow')
  assert.equal((await row.locator('.panelmenu__mode').textContent())?.trim(), 'Hidden')
  await row.locator('.panelmenu__btn', { hasText: 'Show' }).click()
  await page.waitForTimeout(350)
  assert.equal(await page.locator('.outline').count(), 1)
  await closePanelsMenu()
})

await check('the panel layout persists to localStorage', async () => {
  const stored = await read(() => JSON.parse(localStorage.getItem('portage.panels') ?? 'null'))
  assert.equal(stored.outline.mode, 'docked')
  assert.equal(stored.inspector.mode, 'docked')
  assert.equal(stored.run.mode, 'docked')
  for (const id of ['outline', 'inspector', 'run']) {
    assert.equal(typeof stored[id].rect.x, 'number')
    assert.ok(stored[id].rect.w > 0 && stored[id].rect.h > 0)
  }
})

const realErrors = httpErrors.filter((line) => !line.includes('/favicon.ico'))
await browser.close()

if (realErrors.length > 0) {
  console.error('Unexpected HTTP errors:\n  ' + realErrors.join('\n  '))
  failures.push({ label: 'no HTTP errors', error: new Error(realErrors.join(', ')) })
}

console.log(
  failures.length === 0
    ? '\nAll live run/panel checks passed.'
    : `\n${failures.length} live check(s) FAILED.`,
)
process.exit(failures.length === 0 ? 0 : 1)
