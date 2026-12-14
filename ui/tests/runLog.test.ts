// Unit tests for run-log formatting and results selection. Run with: bun test

import { describe, expect, test } from 'bun:test'
import {
  defaultSelection,
  formatCell,
  formatDuration,
  previewCaption,
  rowsLabel,
  runHeadline,
  statusLabel,
  statusTone,
  summarize,
  totalRows,
  type RunNodeJson,
} from '../src/workflow/runLog'

function record(overrides: Partial<RunNodeJson> = {}): RunNodeJson {
  return {
    node_id: 'n1',
    node_type: 'read.csv',
    status: 'ran',
    duration_ms: 12,
    rows: { out: 10 },
    cache_key: 'k',
    message: null,
    hint: null,
    ...overrides,
  }
}

describe('formatDuration', () => {
  test('uses milliseconds, seconds, and handles invalid input', () => {
    expect(formatDuration(0.4)).toBe('<1 ms')
    expect(formatDuration(12.6)).toBe('13 ms')
    expect(formatDuration(1240)).toBe('1.24 s')
    expect(formatDuration(12000)).toBe('12.0 s')
    expect(formatDuration(-1)).toBe('-')
    expect(formatDuration(Number.NaN)).toBe('-')
  })
})

describe('rows', () => {
  test('totals every output port', () => {
    expect(totalRows({ passed: 7, failed: 3 })).toBe(10)
    expect(totalRows({})).toBe(0)
  })

  test('labels single and multi-port rows', () => {
    expect(rowsLabel({ out: 10 })).toBe('10 rows')
    expect(rowsLabel({ out: 1 })).toBe('1 row')
    expect(rowsLabel({ passed: 7, failed: 3 })).toBe('passed 7 · failed 3')
    expect(rowsLabel({})).toBe('No output')
  })
})

describe('status helpers', () => {
  test('plain-language labels and tones', () => {
    expect(statusLabel('ran')).toBe('Ran')
    expect(statusLabel('cached')).toBe('Cached')
    expect(statusLabel('failed')).toBe('Failed')
    expect(statusLabel('not_run')).toBe('Not run')
    expect(statusTone('failed')).toBe('danger')
    expect(statusTone('cached')).toBe('muted')
  })

  test('summarize counts each status', () => {
    const nodes = [
      record(),
      record({ node_id: 'n2', status: 'cached' }),
      record({ node_id: 'n3', status: 'failed' }),
      record({ node_id: 'n4', status: 'not_run' }),
    ]
    expect(summarize(nodes, 42)).toEqual({
      ran: 1,
      cached: 1,
      failed: 1,
      not_run: 1,
      total_ms: 42,
    })
  })
})

describe('runHeadline', () => {
  test('running, all-cached, mixed, and failure cases', () => {
    expect(runHeadline('idle', null)).toBe('No runs yet')
    expect(runHeadline('running', null)).toBe('Running…')
    expect(
      runHeadline('success', { ran: 0, cached: 3, failed: 0, not_run: 0, total_ms: 24 }),
    ).toBe('All 3 nodes cached in 24 ms')
    expect(
      runHeadline('success', { ran: 2, cached: 1, failed: 0, not_run: 0, total_ms: 312 }),
    ).toBe('2 ran · 1 cached in 312 ms')
    expect(
      runHeadline('error', { ran: 1, cached: 0, failed: 1, not_run: 2, total_ms: 90 }),
    ).toBe('1 node failed · 2 not run')
  })
})

describe('defaultSelection', () => {
  test('picks the last node that produced rows', () => {
    const nodes = [
      record({ node_id: 'read', rows: { out: 10 } }),
      record({ node_id: 'write', node_type: 'write.geopackage', rows: { out: 7 } }),
      record({ node_id: 'blocked', status: 'not_run', rows: {} }),
    ]
    expect(defaultSelection(nodes)).toEqual({ nodeId: 'write', port: 'out' })
  })

  test('falls back to the last node with any port, and null when empty', () => {
    const nodes = [record({ node_id: 'failed', status: 'failed', rows: {} })]
    expect(defaultSelection(nodes)).toBeNull()
    expect(defaultSelection([])).toBeNull()
  })
})

describe('preview formatting', () => {
  test('formats nulls, booleans, numbers and long strings', () => {
    expect(formatCell(null)).toBe('-')
    expect(formatCell('')).toBe('-')
    expect(formatCell(true)).toBe('Yes')
    expect(formatCell(3)).toBe('3')
    expect(formatCell(1.23456)).toBe('1.235')
    expect(formatCell('x'.repeat(200)).endsWith('…')).toBe(true)
  })

  test('shows geometry columns as Geometry, not a byte count', () => {
    expect(formatCell('<21 bytes>', 'binary')).toBe('Geometry')
    expect(formatCell(null, 'binary')).toBe('-')
    expect(formatCell('Main St', 'string')).toBe('Main St')
  })

  test('preview caption distinguishes truncated results', () => {
    expect(
      previewCaption({
        node_id: 'n',
        port: 'out',
        total_rows: 1204,
        columns: [],
        rows: [[1], [2]],
        truncated: true,
      }),
    ).toBe('First 2 of 1,204 rows')
    expect(
      previewCaption({
        node_id: 'n',
        port: 'out',
        total_rows: 10,
        columns: [],
        rows: [[1]],
        truncated: false,
      }),
    ).toBe('10 rows')
  })
})
