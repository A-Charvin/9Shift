// Unit tests for the inspector param helpers. Run with: bun test

import { describe, expect, test } from 'bun:test'
import {
  asSchema,
  coerceValue,
  defaultsFromSchema,
  genericFrom,
  genericRowsFrom,
  isFieldRef,
  isObjectList,
  isObjectMap,
  objectListColumns,
  renamesFrom,
  renameRowsFrom,
  sortFrom,
  sortRowsFrom,
  toInputString,
  widgetFor,
} from '../src/workflow/params'

describe('defaultsFromSchema', () => {
  test('collects declared defaults only', () => {
    const schema = asSchema({
      type: 'object',
      properties: {
        path: { type: 'string' },
        emptyasnull: { type: 'boolean', default: true },
        driver: { type: 'string', default: 'GPKG' },
      },
    })
    expect(defaultsFromSchema(schema)).toEqual({ emptyasnull: true, driver: 'GPKG' })
  })

  test('empty schema yields no defaults', () => {
    expect(defaultsFromSchema(asSchema(undefined))).toEqual({})
  })

  test('seeds a required enum with its first choice', () => {
    const schema = asSchema({
      type: 'object',
      properties: {
        action: { type: 'string', enum: ['add', 'rename', 'remove'] },
      },
      required: ['action'],
    })
    expect(defaultsFromSchema(schema)).toEqual({ action: 'add' })
  })

  test('seeds a required boolean and number so a node is born valid', () => {
    const schema = asSchema({
      type: 'object',
      properties: {
        flag: { type: 'boolean' },
        count: { type: 'integer' },
        name: { type: 'string' },
      },
      required: ['flag', 'count', 'name'],
    })
    expect(defaultsFromSchema(schema)).toEqual({ flag: false, count: 0, name: '' })
  })

  test('seeds a required array with an empty array', () => {
    // A required array-of-objects (Manage Attributes' `rows`) must be present,
    // or the engine rejects the node with "'rows' is a required property".
    const schema = asSchema({
      type: 'object',
      properties: { rows: { type: 'array', items: { type: 'object' } } },
      required: ['rows'],
    })
    expect(defaultsFromSchema(schema)).toEqual({ rows: [] })
  })

  test('does not seed an optional array with no default', () => {
    const schema = asSchema({
      type: 'object',
      properties: { note: { type: 'array' } },
      required: [],
    })
    expect(defaultsFromSchema(schema)).toEqual({})
  })
})

describe('coerceValue', () => {
  test('integer parses or drops empty', () => {
    expect(coerceValue({ type: 'integer' }, '4326')).toBe(4326)
    expect(coerceValue({ type: 'integer' }, '  ')).toBeUndefined()
  })

  test('non-numeric integer stays a string', () => {
    expect(coerceValue({ type: 'integer' }, 'abc')).toBe('abc')
  })

  test('enum returns the raw choice', () => {
    expect(coerceValue({ type: 'string', enum: ['INTEGER', 'DOUBLE'] }, 'DOUBLE')).toBe('DOUBLE')
  })

  test('array splits on commas and trims', () => {
    expect(coerceValue({ type: 'array', items: { type: 'string' } }, ' a, b ,, c ')).toEqual([
      'a',
      'b',
      'c',
    ])
  })

  test('boolean parses true/false strings', () => {
    expect(coerceValue({ type: 'boolean' }, 'true')).toBe(true)
    expect(coerceValue({ type: 'boolean' }, 'false')).toBe(false)
  })

  test('plain string passes through', () => {
    expect(coerceValue({ type: 'string' }, 'hello')).toBe('hello')
  })
})

describe('toInputString', () => {
  test('renders values for inputs', () => {
    expect(toInputString(undefined)).toBe('')
    expect(toInputString(4326)).toBe('4326')
    expect(toInputString(['a', 'b'])).toBe('a, b')
  })
})

describe('type detection', () => {
  test('object map', () => {
    expect(isObjectMap({ type: 'object' })).toBe(true)
    expect(isObjectMap({ type: 'string' })).toBe(false)
    expect(isObjectMap({ type: 'array', items: { type: 'string' } })).toBe(false)
  })

  test('object list', () => {
    expect(isObjectList({ type: 'array', items: { type: 'object' } })).toBe(true)
    expect(isObjectList({ type: 'array', items: { type: 'string' } })).toBe(false)
    expect(isObjectList({ type: 'object' })).toBe(false)
  })
})

describe('widgetFor / isFieldRef (schema-driven hints)', () => {
  test('a declared x-widget hint wins', () => {
    expect(widgetFor({ type: 'string', 'x-widget': 'field' })).toBe('field')
    expect(widgetFor({ type: 'string', 'x-widget': 'path' })).toBe('path')
    expect(widgetFor({ type: 'string', 'x-widget': 'expression' })).toBe('expression')
    expect(widgetFor({ type: 'string', 'x-widget': 'function' })).toBe('function')
  })

  test('isFieldRef follows the hint, not the param name', () => {
    // The engine marks column references; the same name without the hint is
    // just text - this is what replaced the hard-coded FIELD_REF_PARAMS list.
    expect(isFieldRef({ type: 'string', 'x-widget': 'field' })).toBe(true)
    expect(isFieldRef({ type: 'string' })).toBe(false)
    expect(isFieldRef({ type: 'string', 'x-widget': 'path' })).toBe(false)
    expect(isFieldRef({ type: 'integer', 'x-widget': 'field' })).toBe(true)
  })

  test('widgets derive from shape when no hint is declared', () => {
    expect(widgetFor({ type: 'object', properties: { a: { type: 'string' } } })).toBe('nested')
    expect(widgetFor({ type: 'object' })).toBe('object-map')
    expect(
      widgetFor({
        type: 'array',
        items: { type: 'object', properties: { field: { type: 'string' }, ascending: { type: 'boolean' } } },
      }),
    ).toBe('sort')
    expect(
      widgetFor({
        type: 'array',
        items: { type: 'object', properties: { input: { type: 'string' } } },
      }),
    ).toBe('rows')
    expect(widgetFor({ type: 'string' })).toBeUndefined()
    expect(widgetFor({ type: 'boolean' })).toBeUndefined()
  })
})

describe('rename rows', () => {
  test('expand an object into rows', () => {
    expect(renameRowsFrom({ OLD: 'NEW', A: 'B' })).toEqual([
      { from: 'OLD', to: 'NEW' },
      { from: 'A', to: 'B' },
    ])
  })

  test('missing value yields one blank row', () => {
    expect(renameRowsFrom(undefined)).toEqual([{ from: '', to: '' }])
    expect(renameRowsFrom({})).toEqual([{ from: '', to: '' }])
  })

  test('collapse rows to an object, dropping blank sources', () => {
    expect(
      renamesFrom([
        { from: 'OLD', to: 'NEW' },
        { from: '  ', to: 'ignored' },
        { from: 'A', to: '' },
      ]),
    ).toEqual({ OLD: 'NEW', A: '' })
  })

  test('round-trips through rows and back', () => {
    const original = { CITY: 'TOWN', ZIP: 'POSTCODE' }
    expect(renamesFrom(renameRowsFrom(original))).toEqual(original)
  })
})

describe('sort rows', () => {
  test('expand an array into rows', () => {
    expect(sortRowsFrom([{ field: 'POP', ascending: false }, { field: 'NAME' }])).toEqual([
      { field: 'POP', ascending: false },
      { field: 'NAME', ascending: true },
    ])
  })

  test('missing value yields one default row', () => {
    expect(sortRowsFrom(undefined)).toEqual([{ field: '', ascending: true }])
    expect(sortRowsFrom([])).toEqual([{ field: '', ascending: true }])
  })

  test('collapse rows to an array, dropping blank fields', () => {
    expect(
      sortFrom([
        { field: 'POP', ascending: false },
        { field: '  ', ascending: true },
        { field: 'NAME', ascending: true },
      ]),
    ).toEqual([
      { field: 'POP', ascending: false },
      { field: 'NAME', ascending: true },
    ])
  })

  test('round-trips through rows and back', () => {
    const original = [
      { field: 'STATE', ascending: true },
      { field: 'POP', ascending: false },
    ]
    expect(sortFrom(sortRowsFrom(original))).toEqual(original)
  })
})

describe('generic rows (schema-driven)', () => {
  const columns = {
    input: { type: 'string' },
    output: { type: 'string' },
    value: { type: 'string' },
    type: { type: 'string', enum: ['integer', 'varchar'] },
  }

  test('reads the per-column schema of an array-of-objects param', () => {
    expect(objectListColumns({ type: 'array', items: { type: 'object', properties: columns } })).toEqual(
      columns,
    )
    expect(objectListColumns({ type: 'array', items: { type: 'string' } })).toBeNull()
    expect(objectListColumns({ type: 'object' })).toBeNull()
  })

  test('expands an array into rows plus one blank row', () => {
    const rows = genericRowsFrom([{ input: 'CITY', output: 'TOWN' }], columns)
    expect(rows).toEqual([
      { input: 'CITY', output: 'TOWN', value: '', type: '' },
      { input: '', output: '', value: '', type: '' },
    ])
  })

  test('a missing value yields a single blank row', () => {
    expect(genericRowsFrom(undefined, columns)).toEqual([
      { input: '', output: '', value: '', type: '' },
    ])
  })

  test('collapses rows to objects, dropping fully blank rows', () => {
    const out = genericFrom(
      [
        { input: 'CITY', output: 'TOWN', value: '', type: '' },
        { input: '', output: '', value: '', type: '' },
        { input: 'ZIP', output: '', value: '00000', type: 'varchar' },
      ],
      columns,
    )
    expect(out).toEqual([
      { input: 'CITY', output: 'TOWN', value: '' },
      { input: 'ZIP', output: '', value: '00000', type: 'varchar' },
    ])
  })

  test('round-trips a Manage Attributes row set', () => {
    const original = [
      { input: 'CITY', output: 'TOWN', value: 'Portland' },
      { input: 'ZIP', output: 'ZIP', value: '97201', type: 'varchar' },
    ]
    expect(genericFrom(genericRowsFrom(original, columns), columns)).toEqual(original)
  })

  test('a numeric column is coerced, a blank number is dropped', () => {
    const numCols = { count: { type: 'integer' } }
    const out = genericFrom([{ count: '7' }, { count: '' }], numCols)
    expect(out).toEqual([{ count: 7 }])
  })
})