import { describe, expect, test } from 'bun:test'
import { freeSlot, overlaps, spiralOffsets } from '../src/workflow/placement'

describe('spiralOffsets', () => {
  test('starts at the center and grows a full ring at a time', () => {
    expect(spiralOffsets(1)[0]).toEqual({ x: 0, y: 0 })
    expect(spiralOffsets(1)).toHaveLength(9)
    expect(spiralOffsets(2)).toHaveLength(25)
    // Every offset in the first ring is one step away on one axis or diagonal.
    for (const point of spiralOffsets(1).slice(1)) {
      expect(Math.max(Math.abs(point.x), Math.abs(point.y))).toBe(1)
    }
  })
})

describe('overlaps', () => {
  test('cards closer than card size plus a gap collide', () => {
    expect(overlaps({ x: 0, y: 0 }, { x: 44, y: 44 })).toBe(true)
    expect(overlaps({ x: 0, y: 0 }, { x: 240, y: 0 })).toBe(false)
    expect(overlaps({ x: 0, y: 0 }, { x: 0, y: 180 })).toBe(false)
  })
})

describe('freeSlot', () => {
  test('centers the first node on the canvas center', () => {
    expect(freeSlot({ x: 500, y: 300 }, [])).toEqual({ x: 400, y: 225 })
  })

  test('moves right, then clockwise, when the center is taken', () => {
    const first = freeSlot({ x: 500, y: 300 }, [])
    const second = freeSlot({ x: 500, y: 300 }, [first])
    const third = freeSlot({ x: 500, y: 300 }, [first, second])
    expect(second).toEqual({ x: first.x + 236, y: first.y })
    expect(third).toEqual({ x: second.x, y: first.y + 176 })
  })

  test('never returns a position that overlaps an existing card', () => {
    const placed = []
    for (let i = 0; i < 9; i += 1) {
      const spot = freeSlot({ x: 500, y: 300 }, placed)
      for (const other of placed) expect(overlaps(spot, other)).toBe(false)
      placed.push(spot)
    }
    expect(new Set(placed.map((p) => `${p.x},${p.y}`)).size).toBe(9)
  })
})
