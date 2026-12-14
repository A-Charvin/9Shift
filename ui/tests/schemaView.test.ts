// Tests for the pure schema-presentation helpers.
//
// These cover the logic the canvas, outline and inspector rely on: mapping
// engine ports to per-node views, humanising DuckDB types, and the field-name
// completion used by the expression editor.

import { describe, expect, test } from 'bun:test'
import type { PropagateResponse, SchemaJson } from '../src/api'
import {
  applyCompletion,
  completionContext,
  crsLabel,
  errorForNode,
  fieldsForNode,
  outputSummary,
  rankFieldCompletions,
  typeLabel,
} from '../src/workflow/schemaView'

function schema(fields: [string, string][], extra: Partial<SchemaJson> = {}): SchemaJson {
  return {
    fields: fields.map(([name, type]) => ({ name, type })),
    ...extra,
  }
}

const propagation: PropagateResponse = {
  schemas: {
    'read_1:out': schema(
      [
        ['STATE', 'varchar'],
        ['POP', 'bigint'],
      ],
      { geometry_field: 'geom', crs: { epsg: 26915 } },
    ),
    'filter_1:passed': schema([['STATE', 'varchar']]),
    'filter_1:failed': schema([['STATE', 'varchar']]),
  },
  errors: {
    field_1: { message: "Unknown column 'STAE'", field: 'STAE', hint: 'Did you mean STATE?' },
    '_graph': { message: 'Cycle detected', field: null, hint: null },
  },
}

describe('typeLabel', () => {
  test('maps DuckDB physical types to familiar words', () => {
    expect(typeLabel('varchar')).toBe('Text')
    expect(typeLabel('bigint')).toBe('Integer')
    expect(typeLabel('double')).toBe('Number')
    expect(typeLabel('boolean')).toBe('Yes/No')
    expect(typeLabel('geometry')).toBe('Geometry')
  })

  test('passes unknown types through untouched', () => {
    expect(typeLabel('decimal(18,4)')).toBe('decimal(18,4)')
    expect(typeLabel(undefined)).toBe('')
  })
})

describe('crsLabel', () => {
  test('prefers an EPSG code', () => {
    expect(crsLabel({ epsg: 4326 })).toBe('EPSG:4326')
  })
  test('falls back to a custom-CRS marker', () => {
    expect(crsLabel({ wkt: 'PROJCS[...]' })).toBe('Custom CRS')
    expect(crsLabel(null)).toBe('')
    expect(crsLabel({})).toBe('')
  })
})

describe('fieldsForNode', () => {
  test('collects fields across every output port of one node', () => {
    const fields = fieldsForNode(propagation, 'filter_1')
    expect(fields.map((f) => f.name)).toEqual(['STATE', 'STATE'])
  })

  test('returns nothing for an unknown node', () => {
    expect(fieldsForNode(propagation, 'nope')).toEqual([])
  })
})

describe('errorForNode / graph error', () => {
  test('reads a node error', () => {
    expect(errorForNode(propagation, 'field_1')?.hint).toBe('Did you mean STATE?')
    expect(errorForNode(propagation, 'read_1')).toBeNull()
  })
})

describe('outputSummary', () => {
  test('reports the engine hint when a node failed', () => {
    const { text, error } = outputSummary(propagation, 'field_1')
    expect(error).toBe(true)
    expect(text).toBe('Did you mean STATE?')
  })

  test('summarises field count and CRS', () => {
    // read_1 has 2 fields; the filter ports are a different node.
    const { text, error } = outputSummary(propagation, 'read_1')
    expect(error).toBe(false)
    expect(text).toBe('2 fields · EPSG:26915')
  })

  test('omits the CRS when there is none', () => {
    expect(outputSummary(propagation, 'filter_1').text).toBe('2 fields')
  })

  test('singular for one field', () => {
    const single: PropagateResponse = {
      schemas: { 'n:out': schema([['A', 'varchar']]) },
      errors: {},
    }
    expect(outputSummary(single, 'n').text).toBe('1 field')
  })

  test('says so when nothing was inferred', () => {
    const empty: PropagateResponse = { schemas: {}, errors: {} }
    expect(outputSummary(empty, 'n').text).toBe('No fields yet')
  })
})

describe('completionContext', () => {
  test('finds the identifier under the caret', () => {
    // Only the text before the caret is the prefix, so completions extend the
    // word the analyst is typing rather than rewriting all of it.
    expect(completionContext('STAE = 1', 2)).toEqual({ prefix: 'ST', start: 0, end: 4 })
    expect(completionContext('STAE = 1', 4)).toEqual({ prefix: 'STAE', start: 0, end: 4 })
  })

  test('finds a trailing identifier', () => {
    expect(completionContext('x AND STAE', 10)).toEqual({ prefix: 'STAE', start: 6, end: 10 })
  })

  test('returns null outside a word', () => {
    expect(completionContext('a = 1', 2)).toBeNull()
    expect(completionContext('', 0)).toBeNull()
  })
})

describe('rankFieldCompletions', () => {
  const fields = ['STATE', 'STATE_NAME', 'STREET', 'POP', 'LATE']

  test('matches case-insensitively', () => {
    expect(rankFieldCompletions('sta', fields)).toContain('STATE')
  })

  test('an exact match beats a prefix match', () => {
    const ranked = rankFieldCompletions('state', ['STATE_NAME', 'STATE'])
    expect(ranked[0]).toBe('STATE')
  })

  test('a prefix match beats a word-boundary match', () => {
    const ranked = rankFieldCompletions('state', ['STATE_NAME', 'STATE'])
    expect(ranked).toEqual(['STATE', 'STATE_NAME'])
  })

  test('a word-boundary match beats a mid-word match', () => {
    // "name" starts a new segment after the underscore in OWNER_NAME, while
    // "name" sits mid-word in FILENAME - OWNER_NAME must come first.
    const ranked = rankFieldCompletions('name', ['FILENAME', 'OWNER_NAME'])
    expect(ranked[0]).toBe('OWNER_NAME')
  })

  test('shortest name wins within the same rank', () => {
    const ranked = rankFieldCompletions('sta', ['STATE_NAME', 'STATE', 'STATION'])
    expect(ranked[0]).toBe('STATE')
  })

  test('empty prefix yields nothing', () => {
    expect(rankFieldCompletions('', fields)).toEqual([])
    expect(rankFieldCompletions('   ', fields)).toEqual([])
  })

  test('respects the limit', () => {
    const many = Array.from({ length: 30 }, (_, i) => `FIELD_${i}`)
    expect(rankFieldCompletions('field', many, 5)).toHaveLength(5)
  })

  test('no match yields an empty list', () => {
    expect(rankFieldCompletions('zzz', fields)).toEqual([])
  })
})

describe('applyCompletion', () => {
  test('replaces the identifier under the caret', () => {
    expect(applyCompletion('STAE = 1', 4, 'STATE')).toEqual({
      text: 'STATE = 1',
      caret: 5,
    })
  })

  test('replaces a partial identifier mid-expression', () => {
    // The caret is after "STAE"; the whole word is replaced by the completion,
    // and the caret lands just past it ("x AND " is 6 chars + "STATE").
    expect(applyCompletion('x AND STAE', 10, 'STATE')).toEqual({
      text: 'x AND STATE',
      caret: 11,
    })
  })

  test('replacing at mid-word keeps the text after the caret', () => {
    // Caret sits inside "STATE_NAME"; completing it must not lose the tail.
    expect(applyCompletion('STATE_NAME = 1', 5, 'STATE_NAME_X')).toEqual({
      text: 'STATE_NAME_X = 1',
      caret: 12,
    })
  })

  test('returns null when the caret is not in a word', () => {
    expect(applyCompletion('a = 1', 2, 'STATE')).toBeNull()
  })
})