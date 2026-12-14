// Click-to-add placement.
//
// A node added from the palette (as opposed to dragged to a precise spot) should
// land in the middle of the visible canvas, in the first free slot. Plain
// cascading offsets overlap - 44px between 200px-wide cards - which turns four
// clicks into an unreadable pile. This module picks a tidy grid slot near the
// center instead, and is pure so the packing rules are unit-tested.

import type { XYPosition } from '@xyflow/react'

export interface PlacementOptions {
  /** Node card width (React Flow sets this on every node). */
  width?: number
  /** A conservative card height; ports add a row or two. */
  height?: number
  /** Horizontal/vertical distance between slot origins. */
  stepX?: number
  stepY?: number
  /** How many rings of slots to try before giving up. */
  rings?: number
}

const DEFAULTS: Required<PlacementOptions> = {
  width: 200,
  height: 150,
  stepX: 236,
  stepY: 176,
  rings: 4,
}

/** Slot offsets in a square spiral: center, then clockwise from the right. */
export function spiralOffsets(rings: number): XYPosition[] {
  const out: XYPosition[] = [{ x: 0, y: 0 }]
  const ring = (k: number) => {
    for (let y = 0; y <= k; y += 1) out.push({ x: k, y })
    for (let x = k - 1; x >= -k; x -= 1) out.push({ x, y: k })
    for (let y = k - 1; y >= -k; y -= 1) out.push({ x: -k, y })
    for (let x = -k + 1; x <= k; x += 1) out.push({ x, y: -k })
    for (let y = -k + 1; y <= -1; y += 1) out.push({ x: k, y })
  }
  for (let k = 1; k <= rings; k += 1) ring(k)
  return out
}

/** Do two top-left node rectangles overlap (with a small breathing gap)? */
export function overlaps(a: XYPosition, b: XYPosition, opts: PlacementOptions = {}): boolean {
  const { width, height } = { ...DEFAULTS, ...opts }
  const gapX = 24
  const gapY = 22
  return Math.abs(a.x - b.x) < width + gapX && Math.abs(a.y - b.y) < height + gapY
}

/** Top-left position for the next click-added node.
 *
 * `center` is the canvas center in flow coordinates; the returned point keeps
 * the new card centered horizontally on it (and slightly above, so the header
 * sits where the eye lands). Existing positions are node top-lefts. */
export function freeSlot(
  center: XYPosition,
  occupied: XYPosition[],
  opts: PlacementOptions = {},
): XYPosition {
  const { width, height, stepX, stepY, rings } = { ...DEFAULTS, ...opts }
  const base = { x: center.x - width / 2, y: center.y - height / 2 }
  const offsets = spiralOffsets(rings)
  for (const offset of offsets) {
    const candidate = { x: base.x + offset.x * stepX, y: base.y + offset.y * stepY }
    if (!occupied.some((other) => overlaps(candidate, other, opts))) return candidate
  }
  return base
}

/** Nudge a drop point so the card does not land on top of an existing one.
 *
 * Overlapping cards are not merely untidy: the upper card's body physically
 * covers its neighbour's port handles, and a drag-to-connect that starts on the
 * wrong element is silently swallowed. Dropping a card exactly where the user
 * released it is the least surprising behaviour, so this only intervenes when
 * the drop would actually collide - then it walks the same spiral `freeSlot`
 * uses to find the nearest clear space.
 *
 * `bounds` is the visible canvas rectangle in flow coordinates. It matters: the
 * spiral searches outward in every direction, so without bounds it will happily
 * move a card *left* into the region under the outline panel, or above the
 * toolbar - places the user cannot see or reach. Candidates outside the bounds
 * are skipped, and a desired point already outside is clamped in.
 *
 * Returns the original point untouched when nothing is in the way. */
export function avoidOverlap(
  desired: XYPosition,
  occupied: XYPosition[],
  opts: PlacementOptions & { bounds?: Bounds } = {},
): XYPosition {
  const { bounds, ...placeOpts } = opts
  const { width, height } = { ...DEFAULTS, ...placeOpts }

  // Clamp the drop into the visible area first, so we never start from a point
  // the user cannot actually see.
  const target = bounds
    ? {
        x: Math.min(Math.max(desired.x, bounds.left), bounds.left + bounds.width - width),
        y: Math.min(Math.max(desired.y, bounds.top), bounds.top + bounds.height - height),
      }
    : desired

  const clear = (candidate: XYPosition) =>
    !occupied.some((other) => overlaps(candidate, other, placeOpts)) &&
    (!bounds ||
      (candidate.x >= bounds.left - 1 &&
        candidate.y >= bounds.top - 1 &&
        candidate.x + width <= bounds.left + bounds.width + 1 &&
        candidate.y + height <= bounds.top + bounds.height + 1))

  if (clear(target)) return target

  const { stepX, stepY, rings } = { ...DEFAULTS, ...placeOpts }
  const offsets = spiralOffsets(rings)
  for (const offset of offsets) {
    const candidate = { x: target.x + offset.x * stepX, y: target.y + offset.y * stepY }
    if (clear(candidate)) return candidate
  }
  return target
}

/** A rectangle in flow coordinates: the visible canvas area. */
export interface Bounds {
  left: number
  top: number
  width: number
  height: number
}
