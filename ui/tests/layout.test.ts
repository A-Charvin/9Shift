// Tests for auto-arrange and drop collision avoidance.
//
// The point of auto-arrange is that overlapping cards hide each other's port
// handles, so these tests assert the stronger property: after arranging, no two
// cards overlap at all - not merely that the columns look tidy.

import { describe, expect, test } from 'bun:test'
import { autoLayout, nodeDepths, type LayoutNode } from '../src/workflow/layout'
import { avoidOverlap, overlaps } from '../src/workflow/placement'

const n = (id: string, height = 150): LayoutNode => ({ id, width: 200, height })

describe('nodeDepths', () => {
  test('a source node is depth 0', () => {
    expect(nodeDepths([n('a')], []).get('a')).toBe(0)
  })

  test('a chain increments depth', () => {
    const edges = [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'c' },
    ]
    const depths = nodeDepths([n('a'), n('b'), n('c')], edges)
    expect(depths.get('a')).toBe(0)
    expect(depths.get('b')).toBe(1)
    expect(depths.get('c')).toBe(2)
  })

  test('depth is the longest path, not the first one found', () => {
    // a -> b -> d and a -> d: d must be depth 2, not 1.
    const edges = [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'd' },
      { source: 'a', target: 'd' },
    ]
    const depths = nodeDepths([n('a'), n('b'), n('d')], edges)
    expect(depths.get('d')).toBe(2)
  })

  test('a fan-out shares one column', () => {
    const edges = [
      { source: 'a', target: 'b' },
      { source: 'a', target: 'c' },
      { source: 'a', target: 'd' },
    ]
    const depths = nodeDepths([n('a'), n('b'), n('c'), n('d')], edges)
    expect(depths.get('b')).toBe(1)
    expect(depths.get('c')).toBe(1)
    expect(depths.get('d')).toBe(1)
  })

  test('edges naming unknown nodes are ignored, not fatal', () => {
    const depths = nodeDepths([n('a'), n('b')], [
      { source: 'ghost', target: 'a' },
      { source: 'a', target: 'b' },
    ])
    expect(depths.get('a')).toBe(0)
    expect(depths.get('b')).toBe(1)
  })

  test('a cycle does not hang the traversal', () => {
    const depths = nodeDepths([n('a'), n('b')], [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'a' },
    ])
    expect(Number.isFinite(depths.get('a'))).toBe(true)
    expect(Number.isFinite(depths.get('b'))).toBe(true)
  })
})

describe('autoLayout', () => {
  test('an empty graph arranges to nothing', () => {
    const result = autoLayout([], [])
    expect(result.columns).toBe(0)
    expect(result.positions.size).toBe(0)
  })

  test('a chain becomes one column per node', () => {
    const result = autoLayout([n('a'), n('b'), n('c')], [
      { source: 'a', target: 'b' },
      { source: 'b', target: 'c' },
    ])
    expect(result.columns).toBe(3)
    const a = result.positions.get('a')
    const b = result.positions.get('b')
    const c = result.positions.get('c')
    expect(a && b && c).toBeTruthy()
    // Strictly increasing x, same y for a single-node column.
    expect(b!.x).toBeGreaterThan(a!.x)
    expect(c!.x).toBeGreaterThan(b!.x)
    expect(a!.y).toBe(b!.y)
  })

  test('a fan-out stacks siblings in one column', () => {
    const result = autoLayout([n('a'), n('b'), n('c')], [
      { source: 'a', target: 'b' },
      { source: 'a', target: 'c' },
    ])
    expect(result.columns).toBe(2)
    const a = result.positions.get('a')
    const b = result.positions.get('b')
    const c = result.positions.get('c')
    expect(b!.x).toBe(c!.x)
    expect(b!.y).not.toBe(c!.y)
    expect(b!.x).toBeGreaterThan(a!.x)
  })

  test('no two cards overlap after arranging', () => {
    // A deliberately awkward graph: uneven fan-out, uneven depths, uneven
    // heights. The guarantee has to hold regardless of shape.
    const nodes = [
      n('read1', 103),
      n('read2', 141),
      n('filter1', 141),
      n('filter2', 122),
      n('create1', 122),
      n('write1', 150),
      n('write2', 150),
    ]
    const edges = [
      { source: 'read1', target: 'filter1' },
      { source: 'read2', target: 'filter2' },
      { source: 'filter1', target: 'create1' },
      { source: 'filter2', target: 'create1' },
      { source: 'create1', target: 'write1' },
      { source: 'create1', target: 'write2' },
    ]
    const { positions } = autoLayout(nodes, edges)
    const placed = nodes.map((node) => ({
      id: node.id,
      position: positions.get(node.id)!,
    }))
    expect(placed.every((p) => p.position)).toBeTruthy()

    for (let i = 0; i < placed.length; i += 1) {
      for (let j = i + 1; j < placed.length; j += 1) {
        const a = placed[i]!
        const b = placed[j]!
        const nodeA = nodes.find((x) => x.id === a.id)!
        const nodeB = nodes.find((x) => x.id === b.id)!
        // Each card is measured on its own axes; heights differ per node type.
        const boxesOverlap =
          Math.abs(a.position.x - b.position.x) < (nodeA.width ?? 200) &&
          Math.abs(a.position.y - b.position.y) <
            ((nodeA.height ?? 150) + (nodeB.height ?? 150)) / 2
        expect(boxesOverlap).toBe(false)
      }
    }
  })

  test('columns are centred on the tallest one', () => {
    // Two in the first column, one in the second: the lone node should sit
    // vertically centred against the pair, not pinned to the top.
    const nodes = [n('a'), n('b'), n('c')]
    const edges = [
      { source: 'a', target: 'c' },
      { source: 'b', target: 'c' },
    ]
    const { positions } = autoLayout(nodes, edges)
    const a = positions.get('a')!
    const b = positions.get('b')!
    const c = positions.get('c')!
    expect(c.y).toBeGreaterThan(a.y)
    expect(c.y).toBeLessThan(b.y)
  })

  test('a single node lands at the origin', () => {
    const { positions } = autoLayout([n('only')], [])
    expect(positions.get('only')).toEqual({ x: 0, y: 0 })
  })

  test('unconnected nodes still get distinct slots', () => {
    const { positions } = autoLayout([n('a'), n('b'), n('c')], [])
    const ys = [...positions.values()].map((p) => p.y)
    expect(new Set(ys).size).toBe(3)
  })
})

describe('avoidOverlap', () => {
  test('leaves a clear drop point untouched', () => {
    const desired = { x: 0, y: 0 }
    expect(avoidOverlap(desired, [{ x: 600, y: 400 }])).toEqual(desired)
  })

  test('moves a drop that would land on an existing card', () => {
    const occupied = [{ x: 0, y: 0 }]
    const moved = avoidOverlap({ x: 10, y: 10 }, occupied)
    expect(overlaps(moved, occupied[0]!)).toBe(false)
  })

  test('the moved position is the nearest clear one', () => {
    // With one card at the origin, the first spiral slot to the right is the
    // expected answer - not some far-flung corner.
    const moved = avoidOverlap({ x: 0, y: 0 }, [{ x: 0, y: 0 }])
    expect(moved.x).toBeGreaterThan(0)
    expect(moved.x).toBeLessThan(400)
  })

  test('finds space in a crowded column', () => {
    const occupied = [
      { x: 0, y: 0 },
      { x: 236, y: 0 },
      { x: 472, y: 0 },
    ]
    const moved = avoidOverlap({ x: 100, y: 0 }, occupied)
    for (const other of occupied) {
      expect(overlaps(moved, other)).toBe(false)
    }
  })

  test('an empty canvas keeps the drop exactly where it happened', () => {
    const desired = { x: 123, y: 456 }
    expect(avoidOverlap(desired, [])).toEqual(desired)
  })

  test('never nudges a card outside the visible canvas', () => {
    // The canvas starts to the right of the outline panel. A drop near its left
    // edge must not be pushed further left, where the card would sit hidden
    // under that panel - unreachable rather than merely untidy.
    const bounds = { left: 300, top: 54, width: 780, height: 846 }
    const occupied = [
      { x: 300, y: 100 },
      { x: 300, y: 300 },
      { x: 300, y: 500 },
    ]
    const placed = avoidOverlap({ x: 305, y: 105 }, occupied, { bounds })
    expect(placed.x).toBeGreaterThanOrEqual(bounds.left)
    expect(placed.x + 200).toBeLessThanOrEqual(bounds.left + bounds.width)
    expect(placed.y).toBeGreaterThanOrEqual(bounds.top)
    expect(placed.y + 150).toBeLessThanOrEqual(bounds.top + bounds.height)
  })

  test('clamps a drop that already landed outside the canvas', () => {
    const bounds = { left: 300, top: 54, width: 780, height: 846 }
    const placed = avoidOverlap({ x: -400, y: -400 }, [], { bounds })
    expect(placed.x).toBeGreaterThanOrEqual(bounds.left)
    expect(placed.y).toBeGreaterThanOrEqual(bounds.top)
  })

  test('finds a free in-bounds slot in a full column', () => {
    const bounds = { left: 0, top: 0, width: 1000, height: 1000 }
    const occupied = [
      { x: 0, y: 0 },
      { x: 0, y: 200 },
      { x: 0, y: 400 },
      { x: 0, y: 600 },
    ]
    const placed = avoidOverlap({ x: 5, y: 5 }, occupied, { bounds })
    expect(placed.x + 200).toBeLessThanOrEqual(bounds.width)
    expect(placed.y + 150).toBeLessThanOrEqual(bounds.height)
    for (const other of occupied) expect(overlaps(placed, other)).toBe(false)
  })
})