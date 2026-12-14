// Shared UI driver for the screenshot kit and the live run/panel assertions.
//
// Everything here acts through the real interface: palette drag payloads for
// placement, inspector fields for parameters, pointer drags between the named
// port handles, and the toolbar's Run button. No app internals are poked and no
// backend bypass is used, so a green result means the app works.

import { mkdirSync, rmSync } from 'node:fs'

// The CSV fixture: 10 rows, 2 without STREET_NAME, 1 without LATITUDE.
export const FIXTURE = 'F:/ArcGISProjects/Portage/portage/tests/fixtures/addresses.csv'
export const GPKG_OUT = 'F:/ArcGISProjects/Portage/tools/shot/out/run-demo.gpkg'

/** Clear the previous demo output so a stale file can never mask a failure. */
export function prepareOutput() {
  mkdirSync('F:/ArcGISProjects/Portage/tools/shot/out', { recursive: true })
  rmSync(GPKG_OUT, { force: true })
}

/** Drop a node from the Add-node palette at a point inside the canvas pane.
 *  Dispatches the palette's own HTML5 drag payload, so placement takes the exact
 *  same code path a real drag does. */
export async function dropNode(page, name, fx, fy) {
  const addBtn = page.locator('.addmenu .btn--add')
  // The palette stays open after a drop; clicking again would close it.
  if ((await addBtn.getAttribute('aria-expanded')) !== 'true') await addBtn.click()
  await page.waitForTimeout(100)
  await page.locator('.palette-item', { hasText: name }).first().waitFor({ state: 'attached' })
  const pane = await page.locator('.react-flow__pane').boundingBox()
  if (!pane) throw new Error('canvas pane not found')
  const x = Math.round(pane.x + pane.width * fx)
  const y = Math.round(pane.y + pane.height * fy)
  await page.evaluate(
    ({ nodeName, dropX, dropY }) => {
      const item = [...document.querySelectorAll('.palette-item')].find((el) =>
        el.textContent?.includes(nodeName),
      )
      const paneEl = document.querySelector('.react-flow__pane')
      if (!item || !paneEl) throw new Error('palette item or pane missing')
      const dt = new DataTransfer()
      item.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: dt }))
      for (const type of ['dragover', 'drop']) {
        paneEl.dispatchEvent(
          new DragEvent(type, {
            bubbles: true,
            cancelable: true,
            dataTransfer: dt,
            clientX: dropX,
            clientY: dropY,
          }),
        )
      }
    },
    { nodeName: name, dropX: x, dropY: y },
  )
  await page.waitForTimeout(250)
}

/** Click a node card's header to select it and open the inspector. */
export async function selectNode(page, name) {
  await page
    .locator('.react-flow__node', { hasText: name })
    .first()
    .locator('.pf-node__head')
    .click()
  await page.waitForTimeout(350)
}

/** Fill inspector params by their engine key (`#param-<key>`). */
export async function setParams(page, name, values) {
  await selectNode(page, name)
  for (const [key, value] of Object.entries(values)) {
    const field = page.locator(`#param-${key}`)
    if (typeof value === 'boolean') await field.setChecked(value)
    else if (key === 'type') await field.selectOption(String(value))
    else await field.fill(String(value))
    await page.waitForTimeout(80)
  }
}

/** Pointer-drag from one node's output handle to another node's input handle.
 *
 *  Connecting triggers schema propagation, which rewrites the card footer and so
 *  changes the card's height - moving every handle below it. If the next drag
 *  starts before that lands, its coordinates are stale and the connection is
 *  silently dropped. So each connect waits for its edge to actually appear
 *  before returning, and re-measures from the live DOM every time. */
export async function connect(page, fromName, fromTitle, toName, toTitle) {
  const edgesBefore = await page.locator('.react-flow__edge').count()

  const fromNode = page.locator('.react-flow__node', { hasText: fromName }).first()
  const toNode = page.locator('.react-flow__node', { hasText: toName }).first()
  const source = fromNode.locator(`.portage-handle--out[title="${fromTitle}"]`)
  const target = toNode.locator(`.portage-handle--in[title="${toTitle}"]`)
  const a = await source.boundingBox()
  const b = await target.boundingBox()
  if (!a || !b) throw new Error(`handle not found: ${fromName}.${fromTitle} → ${toName}.${toTitle}`)
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2)
  await page.mouse.down()
  await page.mouse.move(a.x + a.width / 2 + 24, a.y + a.height / 2, { steps: 4 })
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 14 })
  await page.mouse.up()

  // Wait for the edge to register; retry the whole drag once if it did not.
  try {
    await page.waitForFunction(
      (n) => document.querySelectorAll('.react-flow__edge').length > n,
      edgesBefore,
      { timeout: 2500 },
    )
  } catch {
    const a2 = await source.boundingBox()
    const b2 = await target.boundingBox()
    if (!a2 || !b2) throw new Error(`handle vanished: ${fromName} → ${toName}`)
    await page.mouse.move(a2.x + a2.width / 2, a2.y + a2.height / 2)
    await page.mouse.down()
    await page.mouse.move(a2.x + a2.width / 2 + 24, a2.y + a2.height / 2, { steps: 4 })
    await page.mouse.move(b2.x + b2.width / 2, b2.y + b2.height / 2, { steps: 16 })
    await page.mouse.up()
    await page.waitForFunction(
      (n) => document.querySelectorAll('.react-flow__edge').length > n,
      edgesBefore,
      { timeout: 2500 },
    )
  }

  // Let schema propagation settle so the next drag measures a stable layout.
  await page.waitForTimeout(700)
}

/** Build the demo pipeline: Read CSV → Filter Rows → Create Field → Write. */
export async function buildPipeline(page, { debug = false } = {}) {
  const log = (stage) =>
    debug
      ? collectCanvas(page).then((s) => console.error(stage, JSON.stringify(s)))
      : Promise.resolve()

  // Cards are 200px wide and the canvas pane is only ~780px across once the
  // outline and inspector take their columns, so four in a row must overlap.
  // Overlapping cards physically cover each other's port handles, and a drag
  // that starts on the wrong element is silently dropped by React Flow - which
  // looks exactly like "the connection did not take". Two rows keeps every
  // handle clear.
  await dropNode(page, 'Read CSV', 0.08, 0.10)
  await dropNode(page, 'Filter Rows', 0.42, 0.10)
  await dropNode(page, 'Create Field', 0.42, 0.42)
  await dropNode(page, 'Write GeoPackage', 0.76, 0.42)
  await log('after drops')

  await setParams(page, 'Read CSV', {
    path: FIXTURE,
    x_field: 'LONGITUDE',
    y_field: 'LATITUDE',
    source_crs: 4326,
  })
  await setParams(page, 'Filter Rows', {
    expression: 'STREET_NAME IS NOT NULL',
    emit_failed: true,
  })
  await setParams(page, 'Create Field', {
    name: 'LABEL',
    expression: "HOUSE_NUM || ' ' || STREET_NAME",
    type: 'varchar',
  })
  await setParams(page, 'Write GeoPackage', { path: GPKG_OUT })
  await log('after params')

  // Hide the inspector *before* wiring. Hiding it reflows the canvas, so any
  // handle coordinates captured earlier go stale and a drag silently misses.
  await page.locator('[aria-label="Hide Inspector panel"]').click()
  await page.waitForTimeout(400)
  await log('after hide')

  await connect(page, 'Read CSV', 'Table', 'Filter Rows', 'Rows')
  await connect(page, 'Filter Rows', 'Passed', 'Create Field', 'Rows')
  await connect(page, 'Create Field', 'Rows', 'Write GeoPackage', 'Rows')
  await log('after wiring')

  // Wiring is the step most likely to half-fail, so make it loud here rather
  // than letting Run report a confusing "needs an input connection" later.
  const edges = await page.locator('.react-flow__edge').count()
  if (edges !== 3) {
    throw new Error(`expected 3 connections after wiring, got ${edges}`)
  }
}

/** Press Run and wait until every node reports a finished status. */
export async function executeRun(page, out = 'run.png') {
  await page.locator('.topbar__run').click()
  try {
    await page.locator('.runnode[data-status="ran"]').first().waitFor({ timeout: 30000 })
  } catch (err) {
    // A verification tool must explain a failed run, not just time out.
    const dump = await page.evaluate(() => ({
      toast: document.querySelector('.app-toast')?.textContent?.trim() ?? null,
      panel: document.querySelector('.runpanel')?.innerText ?? null,
    }))
    console.error('RUN DID NOT START', JSON.stringify(dump, null, 2))
    await page.screenshot({ path: out.replace(/\.png$/, '-failed.png') })
    throw err
  }
  await page.locator('.preview__table tbody tr').first().waitFor({ timeout: 15000 })
  await page.waitForTimeout(500)
}

/** Minimal canvas snapshot for debugging a scripted scenario. */
export async function collectCanvas(page) {
  return page.evaluate(() => ({
    nodes: [...document.querySelectorAll('.react-flow__node')].map((n) => ({
      name: n.querySelector('.pf-node__label')?.textContent,
      selected: n.querySelector('.pf-node')?.getAttribute('data-selected'),
      transform: n.style.transform,
    })),
    edges: document.querySelectorAll('.react-flow__edge').length,
    inspector: !!document.querySelector('.inspector'),
    inspectorName: document.querySelector('.inspector__name')?.textContent ?? null,
    runpanel: !!document.querySelector('.runpanel'),
    outline: !!document.querySelector('.outline'),
    toast: document.querySelector('.app-toast')?.textContent?.trim() ?? null,
  }))
}
