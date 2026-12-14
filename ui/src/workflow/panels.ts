// Pure panel-layout logic for the dockable / undockable / floatable shell.
//
// A panel is in exactly one of three modes:
//   docked   - participates in the app grid
//   floating - a fixed window the user can drag around
//   hidden   - not rendered; reveal() docks it again
//
// A docked panel may also be *collapsed* to a thin rail (outline/inspector)
// or strip (run): the mode stays docked, but the body is replaced by a
// reopen tab. Collapsing is separate from hiding (which removes the panel
// from the grid entirely, reopened from the Panels menu).
//
// Kept React-free so transitions, persistence validation and viewport clamping
// are unit-testable with `bun test`.

export type PanelId = 'outline' | 'inspector' | 'run'
export type PanelMode = 'docked' | 'floating' | 'hidden'

export interface PanelRect {
  x: number
  y: number
  w: number
  h: number
}

export interface PanelState {
  mode: PanelMode
  rect: PanelRect
  /** Stacking order among floating panels (higher is in front). */
  z: number
  /** Docked-only: render as a reopen rail instead of the full panel body. */
  collapsed: boolean
}

export interface PanelLayout {
  outline: PanelState
  inspector: PanelState
  run: PanelState
}

export interface Viewport {
  width: number
  height: number
}

export const PANEL_IDS: PanelId[] = ['outline', 'inspector', 'run']

export const PANEL_TITLES: Record<PanelId, string> = {
  outline: 'Workflow',
  inspector: 'Inspector',
  run: 'Run',
}

/** How much of a floating panel must stay on screen (so it can be grabbed). */
export const MIN_VISIBLE = 110
/** Keep the header - the drag handle - inside the viewport vertically. */
export const HEADER_VISIBLE = 46

export const DEFAULT_PANEL_RECTS: Record<PanelId, PanelRect> = {
  outline: { x: 74, y: 92, w: 300, h: 460 },
  inspector: { x: 860, y: 92, w: 350, h: 500 },
  run: { x: 220, y: 400, w: 720, h: 340 },
}

export const INITIAL_LAYOUT: PanelLayout = {
  outline: { mode: 'docked', rect: DEFAULT_PANEL_RECTS.outline, z: 1, collapsed: false },
  inspector: { mode: 'docked', rect: DEFAULT_PANEL_RECTS.inspector, z: 2, collapsed: false },
  // Results stay out of the way until something has been run.
  run: { mode: 'hidden', rect: DEFAULT_PANEL_RECTS.run, z: 3, collapsed: false },
}

function cloneRect(rect: PanelRect): PanelRect {
  return { x: rect.x, y: rect.y, w: rect.w, h: rect.h }
}

function clonePanel(panel: PanelState): PanelState {
  return {
    mode: panel.mode,
    rect: cloneRect(panel.rect),
    z: panel.z,
    collapsed: panel.collapsed ?? false,
  }
}

function cloneLayout(layout: PanelLayout): PanelLayout {
  return {
    outline: clonePanel(layout.outline),
    inspector: clonePanel(layout.inspector),
    run: clonePanel(layout.run),
  }
}

export function isDocked(panel: PanelState): boolean {
  return panel.mode === 'docked'
}

export function isFloating(panel: PanelState): boolean {
  return panel.mode === 'floating'
}

export function isVisible(panel: PanelState): boolean {
  return panel.mode !== 'hidden'
}

export function isCollapsed(panel: PanelState): boolean {
  return panel.mode === 'docked' && panel.collapsed === true
}

export function maxZ(layout: PanelLayout): number {
  return Math.max(layout.outline.z, layout.inspector.z, layout.run.z)
}

/** Move a panel into the app grid. Its remembered floating rect is preserved. */
export function dockPanel(layout: PanelLayout, id: PanelId): PanelLayout {
  const next = cloneLayout(layout)
  next[id].mode = 'docked'
  return next
}

/** Pop a panel out into a draggable window, optionally clamping to a viewport. */
export function floatPanel(
  layout: PanelLayout,
  id: PanelId,
  opts: { viewport?: Viewport; cascade?: number } = {},
): PanelLayout {
  const next = cloneLayout(layout)
  const panel = next[id]
  if (panel.mode !== 'floating') {
    const floatingCount = PANEL_IDS.filter(
      (pid) => next[pid].mode === 'floating' && pid !== id,
    ).length
    const cascade = opts.cascade ?? 24
    panel.rect = {
      ...cloneRect(DEFAULT_PANEL_RECTS[id]),
      x: DEFAULT_PANEL_RECTS[id].x + floatingCount * cascade,
      y: DEFAULT_PANEL_RECTS[id].y + floatingCount * cascade,
    }
  }
  if (opts.viewport) panel.rect = clampRect(panel.rect, opts.viewport)
  panel.mode = 'floating'
  panel.collapsed = false
  panel.z = maxZ(next) + 1
  return next
}

export function hidePanel(layout: PanelLayout, id: PanelId): PanelLayout {
  const next = cloneLayout(layout)
  next[id].mode = 'hidden'
  return next
}

/** Show a hidden panel again. Already-visible panels keep their mode. */
export function revealPanel(layout: PanelLayout, id: PanelId): PanelLayout {
  const next = cloneLayout(layout)
  if (next[id].mode === 'hidden') {
    next[id].mode = 'docked'
    next[id].collapsed = false
  }
  return next
}

/** Collapse a docked panel to its rail. Floating/hidden panels are unaffected
 * (a floating window collapses via its own header controls, not the rail). */
export function collapsePanel(layout: PanelLayout, id: PanelId): PanelLayout {
  const next = cloneLayout(layout)
  if (next[id].mode === 'docked') next[id].collapsed = true
  return next
}

/** Expand a collapsed docked panel back to its full body. */
export function expandPanel(layout: PanelLayout, id: PanelId): PanelLayout {
  const next = cloneLayout(layout)
  next[id].collapsed = false
  return next
}

export function toggleCollapsedPanel(layout: PanelLayout, id: PanelId): PanelLayout {
  return isCollapsed(layout[id]) ? expandPanel(layout, id) : collapsePanel(layout, id)
}

export function togglePanel(layout: PanelLayout, id: PanelId): PanelLayout {
  return layout[id].mode === 'hidden' ? revealPanel(layout, id) : hidePanel(layout, id)
}

/** Move a floating panel, keeping its header reachable. Raises it to the front. */
export function movePanel(
  layout: PanelLayout,
  id: PanelId,
  x: number,
  y: number,
  viewport: Viewport,
): PanelLayout {
  const next = cloneLayout(layout)
  next[id].rect = clampRect({ ...next[id].rect, x, y }, viewport)
  next[id].z = maxZ(next) + 1
  return next
}

export function raisePanel(layout: PanelLayout, id: PanelId): PanelLayout {
  const next = cloneLayout(layout)
  next[id].z = maxZ(next) + 1
  return next
}

/** Minimum floating-panel size (a resize can never go below this). */
export const MIN_PANEL_W = 260
export const MIN_PANEL_H = 180

/** Resize a floating panel by its bottom-right corner, clamped to the viewport
 * and to a sensible minimum. Raises it to the front. */
export function resizePanel(
  layout: PanelLayout,
  id: PanelId,
  w: number,
  h: number,
  viewport: Viewport,
): PanelLayout {
  const next = cloneLayout(layout)
  const vw = Math.max(1, viewport.width)
  const vh = Math.max(1, viewport.height)
  const rect = next[id].rect
  const maxW = Math.max(MIN_PANEL_W, vw - rect.x)
  const maxH = Math.max(MIN_PANEL_H, vh - rect.y)
  const width = Math.min(Math.max(MIN_PANEL_W, w), maxW)
  const height = Math.min(Math.max(MIN_PANEL_H, h), maxH)
  next[id].rect = { ...rect, w: Math.round(width), h: Math.round(height) }
  next[id].z = maxZ(next) + 1
  return next
}

/** Clamp a floating panel so at least MIN_VISIBLE px stays horizontally on
 * screen and its header stays vertically reachable. Oversized panels shrink to
 * the viewport rather than hanging off the edge. */
export function clampRect(rect: PanelRect, viewport: Viewport): PanelRect {
  const vw = Math.max(1, viewport.width)
  const vh = Math.max(1, viewport.height)
  const w = Math.min(Math.max(220, rect.w), vw)
  const h = Math.min(Math.max(160, rect.h), vh)

  let minX = MIN_VISIBLE - w
  const maxX = vw - MIN_VISIBLE
  if (minX > maxX) minX = maxX
  const x = Math.min(Math.max(rect.x, minX), maxX)

  const maxY = Math.max(0, vh - HEADER_VISIBLE)
  const y = Math.min(Math.max(rect.y, 0), maxY)

  return { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) }
}

export function serializePanelLayout(layout: PanelLayout): string {
  return JSON.stringify(layout)
}

function isMode(value: unknown): value is PanelMode {
  return value === 'docked' || value === 'floating' || value === 'hidden'
}

function parsePanel(raw: unknown, fallback: PanelState): PanelState {
  if (!raw || typeof raw !== 'object') return clonePanel(fallback)
  const obj = raw as Record<string, unknown>
  const rect = obj.rect
  if (!rect || typeof rect !== 'object') return clonePanel(fallback)
  const r = rect as Record<string, unknown>
  const numbers = [r.x, r.y, r.w, r.h]
  if (!numbers.every((n) => typeof n === 'number' && Number.isFinite(n))) {
    return clonePanel(fallback)
  }
  if ((r.w as number) <= 0 || (r.h as number) <= 0) return clonePanel(fallback)
  return {
    mode: isMode(obj.mode) ? obj.mode : fallback.mode,
    rect: { x: r.x as number, y: r.y as number, w: r.w as number, h: r.h as number },
    z: typeof obj.z === 'number' && Number.isFinite(obj.z) ? obj.z : fallback.z,
    // Older persisted layouts have no `collapsed` field: expanded by default.
    collapsed: obj.collapsed === true,
  }
}

/** Restore a persisted layout, falling back field-by-field to the defaults when
 * storage is missing, corrupt, or from an older shape. Never throws. */
export function parsePanelLayout(raw: string | null): PanelLayout {
  if (!raw) return cloneLayout(INITIAL_LAYOUT)
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return cloneLayout(INITIAL_LAYOUT)
  }
  if (!parsed || typeof parsed !== 'object') return cloneLayout(INITIAL_LAYOUT)
  const obj = parsed as Record<string, unknown>
  return {
    outline: parsePanel(obj.outline, INITIAL_LAYOUT.outline),
    inspector: parsePanel(obj.inspector, INITIAL_LAYOUT.inspector),
    run: parsePanel(obj.run, INITIAL_LAYOUT.run),
  }
}
