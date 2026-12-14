// Render the running Portage UI to PNG(s) so layout can be verified
// programmatically (pixel sampling) without a vision bridge.
//
//   bun run shot.mjs <url> <out.png> [theme] [palette] [scenario]
//   scenario: empty (default) | populated | inspect | browse | run | panels
//
// "run" builds a real four-node pipeline (Read CSV → Filter Rows → Create Field
// → Write GeoPackage), fills its parameters, connects the named ports by mouse
// drag, presses Run, and waits for the results table. "panels" does the same and
// then exercises the panel system: hide the workflow outline, pop the inspector
// and run panels out into draggable windows, and drag the run window.
//
// The driver lives in pipeline.mjs and is shared with run-test.mjs.

import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright'
import { buildPipeline, executeRun, prepareOutput } from './pipeline.mjs'
import { dropNode } from './pipeline.mjs'

const url = process.argv[2] ?? 'http://localhost:5173/'
const out = process.argv[3] ?? 'shot.png'
const theme = process.argv[4] ?? 'dark'
const palette = process.argv[5] ?? 'teal'
const scenario = process.argv[6] ?? 'empty'

if (scenario === 'run' || scenario === 'panels') prepareOutput()

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
// Keep waits short: Vite's HMR websocket keeps the network busy, so we never
// rely on networkidle - we wait for a real DOM anchor instead.
page.setDefaultTimeout(5000)
page.on('pageerror', (e) => console.error('PAGE ERROR:', e.message))
page.on('console', (m) => {
  if (m.type() === 'error') console.error('CONSOLE ERROR:', m.text())
})
page.on('response', (r) => {
  if (r.status() >= 400) console.error(`HTTP ${r.status()}: ${r.url()}`)
})

await page.addInitScript(
  ({ t, p }) => {
    localStorage.setItem('portage.theme', t)
    localStorage.setItem('portage.palette', p)
    // Every scenario starts from the default panel layout.
    localStorage.removeItem('portage.panels')
  },
  { t: theme, p: palette },
)

await page.goto(url, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.shell', { timeout: 10000 }).catch(() => {})
await page.waitForTimeout(700)

if (scenario === 'populated' || scenario === 'inspect' || scenario === 'browse') {
  const addBtn = page.locator('.addmenu .btn--add')
  const picks =
    scenario === 'inspect' || scenario === 'browse' ? ['Create Field'] : ['Read CSV', 'Filter Rows', 'Create Field', 'Write GeoPackage']
  for (const name of picks) {
    await addBtn.click().catch(() => {})
    await page.waitForTimeout(120)
    const item = page.locator('.palette-item', { hasText: name }).first()
    await item.click({ timeout: 2500 }).catch(() => {})
    await page.waitForTimeout(220)
  }
  await page.keyboard.press('Escape').catch(() => {})
  await page.waitForTimeout(300)

  if (scenario === 'inspect') {
    // Select the node so the inspector panel opens.
    const node = page.locator('.react-flow__node').filter({ hasText: 'Create Field' }).first()
    await node.click({ timeout: 3000 }).catch(() => {})
    await page.waitForTimeout(500)
  }

  if (scenario === 'browse') {
    // Add a Read CSV node, select it, then open the file browser via Browse.
    await addBtn.click().catch(() => {})
    await page.waitForTimeout(120)
    await page.locator('.palette-item', { hasText: 'Read CSV' }).first().click({ timeout: 2500 }).catch(() => {})
    await page.waitForTimeout(250)
    const node = page.locator('.react-flow__node').filter({ hasText: 'Read CSV' }).first()
    await node.click({ timeout: 3000 }).catch(() => {})
    await page.waitForTimeout(500)
    const browseBtn = page.locator('.field__browse').first()
    await browseBtn.click({ timeout: 3000 }).catch(() => {})
    await page.waitForTimeout(700)
  }
}

if (scenario === 'arrange') {
  // Deliberately pile the cards on top of each other - the state in which
  // overlapping cards hide each other's port handles and connections silently
  // fail. One click of Auto-arrange should untangle it.
  await page.locator('[aria-label="Hide Inspector panel"]').click().catch(() => {})
  await page.waitForTimeout(300)
  await dropNode(page, 'Read CSV', 0.2, 0.2)
  await dropNode(page, 'Filter Rows', 0.21, 0.22)
  await dropNode(page, 'Create Field', 0.19, 0.19)
  await dropNode(page, 'Write GeoPackage', 0.2, 0.21)
  await page.waitForTimeout(600)
  await page.locator('.topbar__arrange').click()
  await page.waitForTimeout(1500)
}

if (scenario === 'run' || scenario === 'panels') {
  // Give the graph the full width while we place and wire it.
  await page.locator('[aria-label="Hide Inspector panel"]').click()
  await page.waitForTimeout(400)
  await buildPipeline(page)
  await executeRun(page, out)

  if (scenario === 'panels') {
    // Float the results, then the inspector, and hide the outline: one
    // screenshot now demonstrates hidden + floating + docked states.
    await page.locator('[aria-label="Float Run panel"]').click()
    await page.waitForTimeout(400)
    // Selecting a node reopens the inspector (it was hidden for wiring), so it
    // has a header to pop out.
    await page
      .locator('.react-flow__node', { hasText: 'Filter Rows' })
      .first()
      .locator('.pf-node__head')
      .click()
    await page.waitForTimeout(400)
    await page.locator('[aria-label="Float Inspector panel"]').click()
    await page.waitForTimeout(400)
    await page.locator('[aria-label="Hide Workflow panel"]').click()
    await page.waitForTimeout(400)

    // Drag the results window by its title (not a button) to the lower left,
    // clear of the floating inspector.
    const runTitle = page.locator('.floatpanel .panelhead__title', { hasText: 'Run' })
    const box = await runTitle.boundingBox()
    if (!box) throw new Error('floating run title not found')
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 - 156, box.y + box.height / 2 + 22, { steps: 8 })
    await page.mouse.up()
    await page.waitForTimeout(500)
  }
}

await page.screenshot({ path: out })

const facts = await page.evaluate(() => {
  const text = (el) => el?.textContent?.trim() ?? null
  const runRows = [...document.querySelectorAll('.runnode')].map((el) => ({
    name: text(el.querySelector('.runnode__name')),
    status: el.getAttribute('data-status'),
    meta: text(el.querySelector('.runnode__meta')),
    message: text(el.querySelector('.runnode__msg')),
  }))
  return {
    title: document.title,
    theme: document.documentElement.getAttribute('data-theme'),
    palette: document.documentElement.getAttribute('data-palette'),
    accent: getComputedStyle(document.documentElement).getPropertyValue('--accent').trim(),
    outlineItems: document.querySelectorAll('.outline__item').length,
    canvasNodes: document.querySelectorAll('.react-flow__node').length,
    edges: document.querySelectorAll('.react-flow__edge').length,
    hasCanvas: !!document.querySelector('.canvas'),
    hasOutline: !!document.querySelector('.outline'),
    inspectorOpen: !!document.querySelector('.inspector'),
    inspectorFields: document.querySelectorAll('.inspector .field').length,
    browseOpen: !!document.querySelector('.modal__dialog.browser'),
    browseRows: document.querySelectorAll('.browser__row').length,
    browsePath: text(document.querySelector('.browser__path')),
    hasBrowseBtn: !!document.querySelector('.field__browse'),
    runHeadline: text(document.querySelector('.runpanel .runpill')),
    runSummary: [...document.querySelectorAll('.runsummary__chip, .runsummary__time')].map(text),
    runRows,
    previewTabs: [...document.querySelectorAll('.preview__tab')].map((el) => ({
      name: text(el),
      active: el.getAttribute('data-active'),
    })),
    previewHeaders: [...document.querySelectorAll('.preview__table thead th')].map(text),
    previewFirstRow: [...document.querySelectorAll('.preview__table tbody tr')].slice(0, 3).map((tr) =>
      [...tr.querySelectorAll('td')].map(text),
    ),
    previewCaption: text(document.querySelector('.preview__caption')),
    previewBodyRows: document.querySelectorAll('.preview__table tbody tr').length,
    dockedPanels: [...document.querySelectorAll('.dock .panelhead__title')].map(text),
    floatingPanels: [...document.querySelectorAll('.floatpanel')].map((el) => ({
      label: el.getAttribute('aria-label'),
      rect: (() => {
        const r = el.getBoundingClientRect()
        return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }
      })(),
    })),
    runPanelBg: (() => {
      const el = document.querySelector('.runpanel')
      return el ? getComputedStyle(el).backgroundColor : null
    })(),
    canvasBg: (() => {
      const el = document.querySelector('.canvas')
      return el ? getComputedStyle(el).backgroundColor : null
    })(),
    runPanelRect: (() => {
      const el = document.querySelector('.runpanel')
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }
    })(),
    inspectorRect: (() => {
      const el = document.querySelector('.inspector')
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }
    })(),
    successColor: getComputedStyle(document.documentElement).getPropertyValue('--success').trim(),
    panelBg: (() => {
      const el = document.querySelector('.runpanel')
      return el ? getComputedStyle(el).backgroundColor : null
    })(),
    toast: text(document.querySelector('.app-toast')),
    outlineAddBtn: !!document.querySelector('.outline__add'),
    paletteOpen: !!document.querySelector('.addmenu__popover'),
    paletteItems: document.querySelectorAll('.palette-item').length,
    panelLayout: (() => {
      try {
        return JSON.parse(localStorage.getItem('portage.panels') ?? 'null')
      } catch {
        return null
      }
    })(),
  }
})
console.log(JSON.stringify(facts, null, 2))
if (process.env.SHOT_FACTS) {
  writeFileSync(process.env.SHOT_FACTS, JSON.stringify(facts, null, 2))
}

await browser.close()
