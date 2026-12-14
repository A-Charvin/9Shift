// Unit tests for the NG911 wizard graph builder + profile round-trip.

import { describe, expect, test } from 'bun:test'
import {
  buildNg911Graph,
  CA_PROVINCES,
  defaultOutputPaths,
  effectiveMappings,
  fieldHint,
  idFieldStats,
  isAdminLevel1Field,
  isConditionalField,
  looksLikeDefaultOutputPath,
  mergeMappings,
  parsedComponentsForLayer,
  parseProfile,
  readerTypeForPath,
  serializeProfile,
  type WizardConfig,
} from '../src/workflow/ng911Wizard'

function baseConfig(overrides: Partial<WizardConfig> = {}): WizardConfig {
  return {
    place: 'Frontenac',
    carrier: 'Bell',
    agencyId: 'frontenac.example.gov',
    discrpAgId: 'frontenac.example.gov',
    layer: 'SiteStructureAddressPoint',
    sources: [{ kind: 'file', path: 'C:\\data\\civics.csv' }],
    parseField: 'Location',
    mappings: [
      { target: 'Country', op: 'constant', sources: [], constant: 'CA' },
      { target: 'NGUID', op: 'constant', sources: [], constant: 'manual' },
    ],
    nguid: { field: 'GlobalID', indicator: 'SSAP', agencyId: 'frontenac.example.gov' },
    parity: null,
    language: 'EN',
    gdbPath: 'SiteStructureAddressPoint.gdb',
    gpkgPath: 'SiteStructureAddressPoint.gpkg',
    ...overrides,
  }
}

describe('readerTypeForPath', () => {
  test('maps known extensions, rejects unknown and .gdb', () => {
    expect(readerTypeForPath('a/b/civics.csv')).toBe('read.csv')
    expect(readerTypeForPath('C:\\data\\roads.gpkg')).toBe('read.geopackage')
    expect(readerTypeForPath('roads.gdb')).toBeNull()
    expect(readerTypeForPath('noext')).toBeNull()
  })
})

describe('buildNg911Graph', () => {
  test('SSAP file flow chains parse -> nguid -> build -> both writers', () => {
    const graph = buildNg911Graph(baseConfig())
    expect(graph.nodes.map((n) => n.type)).toEqual([
      'read.csv',
      'ng911.parse_address',
      'ng911.nguid',
      'ng911.build_layer',
      'write.gdb',
      'write.geopackage',
    ])
    const build = graph.nodes.find((n) => n.id === 'build')
    const mappings = build?.params.mappings as { target: string; sources: string[] }[]
    // NGUID upstream mint replaces the manual NGUID mapping with a copy.
    const nguidRows = mappings.filter((m) => m.target === 'NGUID')
    expect(nguidRows).toEqual([{ target: 'NGUID', op: 'copy', sources: ['NGUID'] }])
    // Both writers read the builder output.
    expect(graph.edges.filter((e) => e.to === 'gdb' || e.to === 'gpkg')).toHaveLength(2)
    const gdb = graph.nodes.find((n) => n.id === 'gdb')
    expect(gdb?.params.layer_name).toBe('SiteStructureAddressPoint')
    expect(gdb?.params.target_crs).toBe(4326)
    const gpkg = graph.nodes.find((n) => n.id === 'gpkg')
    expect(gpkg?.params.target_crs).toBe(4326)
  })

  test('RCL URL flow uses read.arcgis and inserts parity derivation', () => {
    const graph = buildNg911Graph(
      baseConfig({
        layer: 'RoadCenterLine',
        sources: [{ kind: 'url', url: 'https://example.invalid/FeatureServer/0' }],
        parseField: null,
        parity: { leftFrom: 'FL', leftTo: 'TL', rightFrom: 'FR', rightTo: 'TR' },
      }),
    )
    expect(graph.nodes.map((n) => n.type)).toContain('read.arcgis')
    expect(graph.nodes.map((n) => n.type)).toContain('ng911.derive_parity')
    expect(graph.nodes.some((n) => n.type === 'ng911.parse_address')).toBe(false)
  })

  test('bulk sources union before the chain', () => {
    const graph = buildNg911Graph(
      baseConfig({
        sources: [
          { kind: 'file', path: 'a.csv' },
          { kind: 'url', url: 'https://example.invalid/FeatureServer/0' },
        ],
      }),
    )
    expect(graph.nodes.map((n) => n.type)).toContain('row.union')
    const unionEdges = graph.edges.filter((e) => e.to === 'union')
    expect(unionEdges.map((e) => e.to_port)).toEqual(['rows_0', 'rows_1'])
  })

  test('blank DateUpdate constant defaults to a run timestamp', () => {
    const graph = buildNg911Graph(
      baseConfig({
        mappings: [
          { target: 'DateUpdate', op: 'constant', sources: [], constant: '' },
        ],
      }),
    )
    const build = graph.nodes.find((n) => n.id === 'build')
    const mappings = build?.params.mappings as { target: string; constant?: unknown }[]
    const stamp = String(mappings.find((m) => m.target === 'DateUpdate')?.constant ?? '')
    expect(stamp).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/)
  })

  test('manual NGUID mapping kept when wizard minting is off', () => {
    const graph = buildNg911Graph(baseConfig({ nguid: null }))
    expect(graph.nodes.some((n) => n.type === 'ng911.nguid')).toBe(false)
    const build = graph.nodes.find((n) => n.id === 'build')
    const mappings = build?.params.mappings as { target: string; constant?: unknown }[]
    expect(mappings.find((m) => m.target === 'NGUID')?.constant).toBe('manual')
  })
})

describe('effectiveMappings derived rewrites', () => {
  test('parse field rewires component targets to parsed columns (SSAP)', () => {
    const rows = effectiveMappings(
      baseConfig({
        mappings: [
          { target: 'St_Name', op: 'copy', sources: ['StreetName'] },
          { target: 'Add_Number', op: 'copy', sources: ['StreetNumber'] },
        ],
      }),
    )
    const byTarget = new Map(rows.map((m) => [m.target, m]))
    expect(byTarget.get('St_Name')?.sources).toEqual(['St_Name'])
    expect(byTarget.get('Add_Number')?.sources).toEqual(['Add_Number'])
    // Optional parsed components are added so parsing is not discarded.
    expect(byTarget.get('St_PosTyp')?.sources).toEqual(['St_PosTyp'])
    expect(byTarget.get('Unit')?.sources).toEqual(['Unit'])
  })

  test('parse components for RCL exclude address-number fields', () => {
    expect(parsedComponentsForLayer('RoadCenterLine')).not.toContain('Add_Number')
    expect(parsedComponentsForLayer('RoadCenterLine')).toContain('St_Name')
    expect(parsedComponentsForLayer('PsapPolygon')).toEqual([])
  })

  test('on_unmatched policy survives effectiveMappings untouched', () => {
    const rows = effectiveMappings(
      baseConfig({
        parseField: null,
        nguid: null,
        mappings: [
          { target: 'St_PosTyp', op: 'copy', sources: ['SUFFIX'], on_unmatched: 'null' },
        ],
      }),
    )
    expect(rows.find((m) => m.target === 'St_PosTyp')?.on_unmatched).toBe('null')
  })

  test('minted NGUID replaces any manual NGUID mapping', () => {
    const rows = effectiveMappings(
      baseConfig({
        parseField: null,
        parity: null,
        nguid: { field: 'GlobalID', indicator: 'SSAP', agencyId: 'frontenac.example.gov' },
        mappings: [
          { target: 'NGUID', op: 'constant', sources: [], constant: 'manual' },
        ],
      }),
    )
    expect(rows.find((m) => m.target === 'NGUID')).toEqual({
      target: 'NGUID',
      op: 'copy',
      sources: ['NGUID'],
    })
  })

  test('derived parity replaces source parity mappings', () => {
    const rows = effectiveMappings(
      baseConfig({
        layer: 'RoadCenterLine',
        parseField: null,
        nguid: null,
        parity: { leftFrom: 'FL', leftTo: 'TL', rightFrom: 'FR', rightTo: 'TR' },
        mappings: [
          { target: 'Parity_R', op: 'copy', sources: ['RIGHT_SIDE_PARITY'] },
        ],
      }),
    )
    const byTarget = new Map(rows.map((m) => [m.target, m]))
    expect(byTarget.get('Parity_R')?.sources).toEqual(['Parity_R'])
    expect(byTarget.get('Parity_L')?.sources).toEqual(['Parity_L'])
  })

  test('blank copy/concat placeholder rows are dropped', () => {
    const rows = effectiveMappings(
      baseConfig({
        parseField: null,
        nguid: null,
        parity: null,
        mappings: [
          { target: 'A1', op: 'copy', sources: [] },
          { target: 'Unit', op: 'concat', sources: [''] },
          { target: 'St_Name', op: 'copy', sources: ['StreetName'] },
          { target: 'DateUpdate', op: 'constant', sources: [], constant: '' },
        ],
      }),
    )
    const targets = rows.map((m) => m.target)
    expect(targets).not.toContain('A1')
    expect(targets).not.toContain('Unit')
    expect(targets).toContain('St_Name')
    expect(targets).toContain('DateUpdate')
  })
})

describe('fieldHint', () => {
  test('admin levels explained in plain language', () => {
    expect(fieldHint('A1')).toContain('Province')
    expect(fieldHint('A3')).toContain('municipality')
  })

  test('lifecycle dates explain blank-is-normal', () => {
    expect(fieldHint('Effective')).toContain('usually blank')
    expect(fieldHint('Expire')).toContain('retired')
  })

  test('unknown field with domain falls back to the list rule', () => {
    expect(fieldHint('RoadClass')).toContain('NENA list')
    expect(fieldHint('NoSuchField')).toBe('')
  })
})

describe('CA_PROVINCES (A1 pick-list)', () => {
  test('13 unique Canadian codes including ON', () => {
    expect(CA_PROVINCES).toHaveLength(13)
    expect(new Set(CA_PROVINCES.map((p) => p.code)).size).toBe(13)
    expect(CA_PROVINCES.find((p) => p.code === 'ON')?.name).toBe('Ontario')
    expect(CA_PROVINCES.find((p) => p.code === 'QC')?.name).toBe('Quebec')
  })

  test('isAdminLevel1Field matches A1 family only', () => {
    expect(isAdminLevel1Field('A1')).toBe(true)
    expect(isAdminLevel1Field('A1_L')).toBe(true)
    expect(isAdminLevel1Field('A1_R')).toBe(true)
    expect(isAdminLevel1Field('A2')).toBe(false)
    expect(isAdminLevel1Field('Country')).toBe(false)
  })
})

describe('isConditionalField (NENA tier)', () => {
  test('SSAP civic content is conditional, identity is not', () => {
    expect(isConditionalField('SiteStructureAddressPoint', 'Add_Number')).toBe(true)
    expect(isConditionalField('SiteStructureAddressPoint', 'St_Name')).toBe(true)
    expect(isConditionalField('SiteStructureAddressPoint', 'A1')).toBe(false)
    expect(isConditionalField('SiteStructureAddressPoint', 'Effective')).toBe(false)
    expect(isConditionalField('SiteStructureAddressPoint', 'Expire')).toBe(false)
  })

  test('RCL ranges are required-tier, road class is plain optional', () => {
    expect(isConditionalField('RoadCenterLine', 'FromAddr_L')).toBe(false)
    expect(isConditionalField('RoadCenterLine', 'RoadClass')).toBe(false)
    expect(isConditionalField('RoadCenterLine', 'A3_L')).toBe(true)
    expect(isConditionalField(undefined, 'Add_Number')).toBe(false)
  })
})

describe('mergeMappings', () => {
  test('existing user edits win over fresh suggestions', () => {
    const existing = [
      { target: 'A1', op: 'constant' as const, sources: [], constant: 'ON' },
    ]
    const fresh = [
      { target: 'A1', op: 'copy' as const, sources: [] },
      { target: 'St_Name', op: 'copy' as const, sources: ['StreetName'] },
    ]
    const merged = mergeMappings(existing, fresh)
    expect(merged.find((m) => m.target === 'A1')?.constant).toBe('ON')
    expect(merged.find((m) => m.target === 'St_Name')?.sources).toEqual(['StreetName'])
  })
})

describe('idFieldStats', () => {
  test('counts blanks, distinct and duplicates', () => {
    const rows = [{ id: 'a' }, { id: 'b' }, { id: 'a' }, { id: '' }, { id: null }]
    const stats = idFieldStats(rows, 'id')
    expect(stats).toEqual({ total: 5, blanks: 2, distinct: 2, duplicates: 1 })
  })
})

describe('profiles', () => {
  test('serialize/parse round-trips a config', () => {
    const config = baseConfig()
    expect(parseProfile(serializeProfile(config))).toEqual(config)
  })

  test('malformed profiles parse to null', () => {
    expect(parseProfile('{nope')).toBeNull()
    expect(parseProfile('{"layer": 3}')).toBeNull()
  })

  test('default output paths carry place, indicator and UTC timestamp', () => {
    const now = new Date('2026-12-11T20:03:27.000Z')
    expect(defaultOutputPaths('RoadCenterLine', 'Frontenac', now)).toEqual({
      gdbPath: 'NG911_Frontenac_RCL_20261211T200327Z.gdb',
      gpkgPath: 'NG911_Frontenac_RCL_20261211T200327Z.gpkg',
    })
    expect(defaultOutputPaths('SiteStructureAddressPoint', '', now).gdbPath).toBe(
      'NG911_SSAP_20261211T200327Z.gdb',
    )
    expect(defaultOutputPaths('RoadCenterLine', 'Lennox & Addington', now).gdbPath).toBe(
      'NG911_Lennox-Addington_RCL_20261211T200327Z.gdb',
    )
  })

  test('looksLikeDefaultOutputPath recognises generated names only', () => {
    expect(looksLikeDefaultOutputPath('NG911_Frontenac_RCL_20261211T200327Z.gdb', 'RoadCenterLine')).toBe(true)
    expect(looksLikeDefaultOutputPath('RoadCenterLine.gdb', 'RoadCenterLine')).toBe(true)
    expect(looksLikeDefaultOutputPath('Frontenac.gdb', 'RoadCenterLine')).toBe(false)
    expect(looksLikeDefaultOutputPath('C:\\out\\My Roads.gpkg', 'RoadCenterLine')).toBe(false)
  })
})
