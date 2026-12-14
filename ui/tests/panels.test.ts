// Unit tests for the dockable / floatable panel layout. Run with: bun test

import { describe, expect, test } from 'bun:test'
import {
  DEFAULT_PANEL_RECTS,
  INITIAL_LAYOUT,
  MIN_PANEL_H,
  MIN_PANEL_W,
  clampRect,
  collapsePanel,
  dockPanel,
  expandPanel,
  floatPanel,
  hidePanel,
  isCollapsed,
  movePanel,
  parsePanelLayout,
  raisePanel,
  resizePanel,
  revealPanel,
  serializePanelLayout,
  toggleCollapsedPanel,
  togglePanel,
} from '../src/workflow/panels'

const viewport = { width: 1280, height: 800 }

describe('panel modes', () => {
  test('default layout docks the outline and inspector, hides results', () => {
    expect(INITIAL_LAYOUT.outline.mode).toBe('docked')
    expect(INITIAL_LAYOUT.inspector.mode).toBe('docked')
    expect(INITIAL_LAYOUT.run.mode).toBe('hidden')
  })

  test('float then dock keeps the remembered floating rectangle', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'inspector', { viewport })
    expect(floated.inspector.mode).toBe('floating')
    expect(floated.inspector.z).toBeGreaterThan(INITIAL_LAYOUT.inspector.z)

    const docked = dockPanel(floated, 'inspector')
    expect(docked.inspector.mode).toBe('docked')
    expect(docked.inspector.rect).toEqual(floated.inspector.rect)
  })

  test('hide and reveal: reveal docks a hidden panel', () => {
    const hidden = hidePanel(INITIAL_LAYOUT, 'run')
    expect(hidden.run.mode).toBe('hidden')
    expect(revealPanel(hidden, 'run').run.mode).toBe('docked')
  })

  test('reveal leaves an already-floating panel floating', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'outline', { viewport })
    expect(revealPanel(floated, 'outline').outline.mode).toBe('floating')
  })

  test('toggle hides a visible panel and reveals a hidden one', () => {
    expect(togglePanel(INITIAL_LAYOUT, 'outline').outline.mode).toBe('hidden')
    expect(togglePanel(INITIAL_LAYOUT, 'run').run.mode).toBe('docked')
  })

  test('collapse rails a docked panel without hiding it; expand restores it', () => {
    const collapsed = collapsePanel(INITIAL_LAYOUT, 'outline')
    expect(collapsed.outline.mode).toBe('docked')
    expect(isCollapsed(collapsed.outline)).toBe(true)
    expect(isCollapsed(collapsed.inspector)).toBe(false)

    const expanded = expandPanel(collapsed, 'outline')
    expect(isCollapsed(expanded.outline)).toBe(false)
    expect(expanded.outline.rect).toEqual(INITIAL_LAYOUT.outline.rect)
  })

  test('toggleCollapsed flips a docked panel both ways', () => {
    const once = toggleCollapsedPanel(INITIAL_LAYOUT, 'inspector')
    expect(isCollapsed(once.inspector)).toBe(true)
    expect(isCollapsed(toggleCollapsedPanel(once, 'inspector').inspector)).toBe(false)
  })

  test('collapse does not apply to floating or hidden panels', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'outline', { viewport })
    expect(isCollapsed(collapsePanel(floated, 'outline').outline)).toBe(false)
    // The run panel starts hidden: collapsing it is a no-op until revealed.
    expect(isCollapsed(collapsePanel(INITIAL_LAYOUT, 'run').run)).toBe(false)
  })

  test('floating a collapsed panel clears the collapse; reveal expands', () => {
    const collapsed = collapsePanel(INITIAL_LAYOUT, 'outline')
    expect(floatPanel(collapsed, 'outline', { viewport }).outline.collapsed).toBe(false)

    const hiddenCollapsed = hidePanel(collapsed, 'outline')
    expect(revealPanel(hiddenCollapsed, 'outline').outline.collapsed).toBe(false)
  })

  test('floating panels cascade instead of stacking exactly', () => {
    const first = floatPanel(INITIAL_LAYOUT, 'outline', { viewport })
    const second = floatPanel(first, 'inspector', { viewport })
    expect(second.inspector.rect.x).not.toBe(second.outline.rect.x)
    expect(second.inspector.z).toBeGreaterThan(second.outline.z)
  })

  test('raise brings a panel to the front without changing its mode', () => {
    const raised = raisePanel(INITIAL_LAYOUT, 'outline')
    expect(raised.outline.z).toBeGreaterThan(raised.inspector.z)
    expect(raised.outline.mode).toBe('docked')
  })

  test('resize grows a floating panel and clamps to a minimum', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'outline', { viewport })
    const bigger = resizePanel(floated, 'outline', 500, 600, viewport)
    expect(bigger.outline.rect.w).toBe(500)
    expect(bigger.outline.rect.h).toBe(600)
    expect(bigger.outline.z).toBeGreaterThan(floated.outline.z)

    const tiny = resizePanel(bigger, 'outline', 10, 10, viewport)
    expect(tiny.outline.rect.w).toBe(MIN_PANEL_W)
    expect(tiny.outline.rect.h).toBe(MIN_PANEL_H)
  })

  test('resize never pushes a panel past the viewport edge', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'inspector', { viewport })
    const huge = resizePanel(floated, 'inspector', 5000, 5000, viewport)
    expect(huge.inspector.rect.x + huge.inspector.rect.w).toBeLessThanOrEqual(viewport.width)
    expect(huge.inspector.rect.y + huge.inspector.rect.h).toBeLessThanOrEqual(viewport.height)
  })
})

describe('viewport clamping', () => {
  test('keeps at least MIN_VISIBLE px of a dragged panel on screen', () => {
    const rect = clampRect({ x: -9999, y: -9999, w: 300, h: 400 }, viewport)
    expect(rect.x).toBe(110 - 300)
    expect(rect.y).toBe(0)
  })

  test('a panel dragged far right stops with its header visible', () => {
    const rect = clampRect({ x: 9999, y: 9999, w: 300, h: 400 }, viewport)
    expect(rect.x).toBe(1280 - 110)
    expect(rect.y).toBe(800 - 46)
  })

  test('an oversized floating panel shrinks to the viewport', () => {
    const rect = clampRect({ x: 10, y: 10, w: 4000, h: 4000 }, viewport)
    expect(rect.w).toBe(1280)
    expect(rect.h).toBe(800)
  })

  test('movePanel clamps and raises in one step', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'outline', { viewport })
    const moved = movePanel(floated, 'outline', 5000, -50, viewport)
    expect(moved.outline.rect.x).toBe(1280 - 110)
    expect(moved.outline.rect.y).toBe(0)
    expect(moved.outline.z).toBeGreaterThan(floated.outline.z)
  })
})

describe('persistence', () => {
  test('round-trips a layout', () => {
    const floated = floatPanel(INITIAL_LAYOUT, 'run', { viewport })
    const restored = parsePanelLayout(serializePanelLayout(floated))
    expect(restored).toEqual(floated)
  })

  test('collapsed state round-trips; old layouts without the field expand', () => {
    const collapsed = collapsePanel(INITIAL_LAYOUT, 'inspector')
    expect(parsePanelLayout(serializePanelLayout(collapsed))).toEqual(collapsed)

    const legacy = parsePanelLayout(
      JSON.stringify({
        outline: { mode: 'docked', rect: DEFAULT_PANEL_RECTS.outline, z: 1 },
      }),
    )
    expect(legacy.outline.collapsed).toBe(false)
  })

  test('corrupt storage falls back to defaults without throwing', () => {
    expect(parsePanelLayout('{not json')).toEqual(INITIAL_LAYOUT)
    expect(parsePanelLayout(null)).toEqual(INITIAL_LAYOUT)
    expect(parsePanelLayout('"a string"')).toEqual(INITIAL_LAYOUT)
  })

  test('bad individual panels fall back field-by-field', () => {
    const restored = parsePanelLayout(
      JSON.stringify({
        outline: { mode: 'floating', rect: { x: 10, y: 10, w: 0, h: 200 }, z: 4 },
        inspector: { mode: 'sideways' },
        run: 'nope',
      }),
    )
    expect(restored.outline.rect).toEqual(DEFAULT_PANEL_RECTS.outline)
    expect(restored.inspector.mode).toBe(INITIAL_LAYOUT.inspector.mode)
    expect(restored.run).toEqual(INITIAL_LAYOUT.run)
  })
})
