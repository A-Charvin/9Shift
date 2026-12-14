// Unit tests for run validation and canvas → engine graph serialization.

import { describe, expect, test } from 'bun:test'
import type { Edge } from '@xyflow/react'
import type { NineShiftNode } from '../src/hooks/useWorkflow'
import {
  cleanParams,
  isAbsoluteUiPath,
  joinUiPath,
  matchingExtension,
  missingRequiredParams,
  relativizeWriterPaths,
  resolveRelativeOutputs,
  suggestedOutputStem,
  toEngineGraph,
  validateRunGraph,
  withDefaultExtension,
  type EngineGraph,
} from '../src/workflow/runGraph'

function node(
  id: string,
  typeId: string,
  params: Record<string, unknown> = {},
  opts: { inputs?: string[]; outputs?: string[]; required?: string[] } = {},
): NineShiftNode {
  const inputs = Object.fromEntries(
    (opts.inputs ?? []).map((p) => [p, { name: p, label: p, accepts_multiple: false, geometry: false }]),
  )
  const outputs = Object.fromEntries(
    (opts.outputs ?? ['out']).map((p) => [p, { name: p, label: p, accepts_multiple: false, geometry: false }]),
  )
  return {
    id,
    type: 'nineshift',
    position: { x: 0, y: 0 },
    data: {
      typeId,
      category: 'transform',
      label: typeId,
      description: '',
      inputs,
      outputs,
      schema: {
        type: 'object',
        properties: Object.fromEntries((opts.required ?? []).map((k) => [k, { type: 'string' }])),
        required: opts.required ?? [],
      },
      params,
    },
  }
}

function edge(source: string, target: string, sourceHandle = 'out', targetHandle = 'in'): Edge {
  return { id: `${source}-${target}`, source, target, sourceHandle, targetHandle }
}

describe('missingRequiredParams', () => {
  test('flags absent, blank and empty-array required params', () => {
    const n = node('r', 'read.csv', { path: '  ', nullstr: [] }, { required: ['path', 'nullstr'] })
    expect(missingRequiredParams(n)).toEqual(['path', 'nullstr'])
  })

  test('accepts real values including false and zero', () => {
    const n = node('r', 'read.csv', { path: '/x.csv', flag: false, n: 0 }, {
      required: ['path', 'flag', 'n'],
    })
    expect(missingRequiredParams(n)).toEqual([])
  })
})

describe('validateRunGraph', () => {
  test('refuses an empty workflow with a plain reason', () => {
    const r = validateRunGraph([], [])
    expect(r.ok).toBe(false)
    expect(r.reason).toMatch(/at least one node/i)
  })

  test('requires an input connection before params', () => {
    const read = node('r', 'read.csv', { path: '/x.csv' }, { required: ['path'] })
    const filter = node('f', 'row.filter', {}, { inputs: ['in'], outputs: ['passed', 'failed'], required: ['expression'] })
    const r = validateRunGraph([read, filter], [])
    expect(r.ok).toBe(false)
    expect(r.nodeId).toBe('f')
    expect(r.reason).toMatch(/needs an input connection/i)
  })

  test('names the missing config and the node to fix', () => {
    const read = node('r', 'read.csv', {}, { required: ['path'] })
    const r = validateRunGraph([read], [])
    expect(r.ok).toBe(false)
    expect(r.nodeId).toBe('r')
    expect(r.reason).toMatch(/needs its file/i)
  })

  test('accepts a connected, configured workflow', () => {
    const read = node('r', 'read.csv', { path: '/x.csv' }, { required: ['path'] })
    const write = node('w', 'write.geopackage', { path: '/x.gpkg' }, {
      inputs: ['in'],
      required: ['path'],
    })
    const r = validateRunGraph([read, write], [edge('r', 'w')])
    expect(r.ok).toBe(true)
  })
})

describe('cleanParams', () => {
  test('drops blank, null and empty-array values but keeps false and zero', () => {
    expect(
      cleanParams({ a: '', b: 'x', c: null, d: undefined, e: false, f: 0, g: [] }),
    ).toEqual({ b: 'x', e: false, f: 0 })
  })

  test('keeps a required key even when it is an empty string', () => {
    // Dropping it would make the engine report "'name' is a required property"
    // instead of letting the node's own validation give a fixable hint.
    expect(cleanParams({ name: '', expression: '' }, ['name', 'expression'])).toEqual({
      name: '',
      expression: '',
    })
  })

  test('still drops an optional empty key alongside a required one', () => {
    expect(cleanParams({ name: 'X', note: '' }, ['name'])).toEqual({ name: 'X' })
  })
})

describe('toEngineGraph', () => {
  test('maps handles to engine ports and cleans params', () => {
    const read = node('r', 'read.csv', { path: '/x.csv', delimiter: '' }, { required: ['path'] })
    const filter = node('f', 'row.filter', { expression: "STATE = 'MN'" }, {
      inputs: ['in'],
      outputs: ['passed', 'failed'],
    })
    const graph = toEngineGraph([read, filter], [edge('r', 'f', 'out', 'in')])
    expect(graph.nodes).toEqual([
      { id: 'r', type: 'read.csv', params: { path: '/x.csv' } },
      { id: 'f', type: 'row.filter', params: { expression: "STATE = 'MN'" } },
    ])
    expect(graph.edges).toEqual([{ from: 'r', to: 'f', from_port: 'out', to_port: 'in' }])
    expect(graph.params).toEqual({})
  })

  test('preserves named output ports and falls back to the first declared port', () => {
    const read = node('r', 'read.csv', { path: '/x.csv' })
    const filter = node('f', 'row.filter', { expression: '1=1' }, {
      inputs: ['in'],
      outputs: ['passed', 'failed'],
    })
    const graph = toEngineGraph(
      [read, filter],
      [
        { id: 'e1', source: 'r', target: 'f', sourceHandle: 'out', targetHandle: 'in' },
        { id: 'e2', source: 'f', target: 'r', sourceHandle: null, targetHandle: null },
      ],
    )
    expect(graph.edges[1]).toEqual({ from: 'f', to: 'r', from_port: 'passed', to_port: 'in' })
  })
})

describe('output path helpers', () => {
  test('recognises drive, rooted and UNC paths as absolute', () => {
    expect(isAbsoluteUiPath('C:\\data\\out.geojson')).toBe(true)
    expect(isAbsoluteUiPath('C:/data/out.geojson')).toBe(true)
    expect(isAbsoluteUiPath('/data/out.geojson')).toBe(true)
    expect(isAbsoluteUiPath('\\\\server\\share\\out.geojson')).toBe(true)
    expect(isAbsoluteUiPath('out.geojson')).toBe(false)
    expect(isAbsoluteUiPath('sub/out.geojson')).toBe(false)
  })

  test('joins with the separator the directory uses', () => {
    expect(joinUiPath('C:\\out', 'x.csv')).toBe('C:\\out\\x.csv')
    expect(joinUiPath('/out/', 'x.csv')).toBe('/out/x.csv')
    expect(joinUiPath('/out', 'x.csv')).toBe('/out/x.csv')
  })

  test('appends the default ending only when the name has none', () => {
    expect(withDefaultExtension('people', ['.geojson'])).toBe('people.geojson')
    expect(withDefaultExtension('dir/people', ['.geojson'])).toBe('dir/people.geojson')
    expect(withDefaultExtension('people.csv', ['.geojson'])).toBe('people.csv')
    expect(withDefaultExtension('people', undefined)).toBe('people')
    expect(withDefaultExtension('people', [])).toBe('people')
  })
})

describe('resolveRelativeOutputs', () => {
  function graph(nodes: EngineGraph['nodes']): EngineGraph {
    return { nodes, edges: [], params: {} }
  }

  test('rewrites a bare relative writer path onto ${output_dir} and names the flow', () => {
    const out = resolveRelativeOutputs(
      graph([
        { id: 'r', type: 'read.csv', params: { path: 'people.csv' } },
        { id: 'w', type: 'write.geojson', params: { path: 'people_out.geojson' } },
      ]),
      'my flow',
    )
    expect(out.params).toEqual({ flow_name: 'my flow' })
    expect(out.nodes[0].params.path).toBe('people.csv')
    expect(out.nodes[1].params.path).toBe('${output_dir}/people_out.geojson')
  })

  test('leaves absolute, variable and blank writer paths alone', () => {
    const out = resolveRelativeOutputs(
      graph([
        { id: 'a', type: 'write.geojson', params: { path: 'C:\\data\\x.geojson' } },
        { id: 'b', type: 'write.geojson', params: { path: '${output_dir}/x.geojson' } },
        { id: 'c', type: 'write.geojson', params: { path: '' } },
        { id: 'd', type: 'write.geojson', params: {} },
      ]),
      'f',
    )
    expect(out.nodes.map((n) => n.params.path)).toEqual([
      'C:\\data\\x.geojson',
      '${output_dir}/x.geojson',
      '',
      undefined,
    ])
  })

  test('does not mutate the input graph', () => {
    const input = graph([{ id: 'w', type: 'write.csv', params: { path: 'x.csv' } }])
    resolveRelativeOutputs(input, 'f')
    expect(input.nodes[0].params.path).toBe('x.csv')
    expect(input.params).toEqual({})
  })
})

describe('suggestedOutputStem', () => {
  test('derives the stem from the nearest upstream reader', () => {
    const read = node('r', 'read.csv', { path: 'C:\\data\\people.csv' })
    const write = node('w', 'write.geojson', {}, { inputs: ['in'] })
    expect(suggestedOutputStem([read, write], [edge('r', 'w')], 'w')).toBe('people_out')
  })

  test('falls back to "output" with no upstream reader', () => {
    const write = node('w', 'write.geojson', {}, { inputs: ['in'] })
    expect(suggestedOutputStem([write], [], 'w')).toBe('output')
  })
})

describe('matchingExtension', () => {
  test('recognises compound endings by longest match', () => {
    expect(matchingExtension('flow.nineshift.json', ['.nineshift.json'])).toBe('.nineshift.json')
    expect(matchingExtension('flow.nineshift.json', ['.json', '.nineshift.json'])).toBe(
      '.nineshift.json',
    )
  })

  test('is case-insensitive and returns the declared casing', () => {
    expect(matchingExtension('OUT.GEOJSON', ['.geojson'])).toBe('.geojson')
  })

  test('returns empty for other endings, no ending, or no accepted endings', () => {
    expect(matchingExtension('out.csv', ['.geojson'])).toBe('')
    expect(matchingExtension('out', ['.geojson'])).toBe('')
    expect(matchingExtension('out.geojson', undefined)).toBe('')
    expect(matchingExtension('out.geojson', [])).toBe('')
  })
})

describe('relativizeWriterPaths', () => {
  const outputsDir = 'C:\\Users\\example\\9Shift\\Outputs\\my-flow'

  test('strips the outputs folder from absolute writer paths', () => {
    const w = node('w', 'write.geojson', {
      path: 'C:\\Users\\example\\9Shift\\Outputs\\my-flow\\people_out.geojson',
    })
    expect(relativizeWriterPaths([w], outputsDir)[0].data.params.path).toBe(
      'people_out.geojson',
    )
  })

  test('keeps subfolders and tolerates forward slashes', () => {
    const w = node('w', 'write.csv', {
      path: 'C:/Users/example/9Shift/Outputs/my-flow/batch/x.csv',
    })
    expect(relativizeWriterPaths([w], outputsDir)[0].data.params.path).toBe('batch/x.csv')
  })

  test('leaves paths outside the outputs folder alone, incl. prefix collisions', () => {
    const a = node('a', 'write.geojson', { path: 'C:\\data\\out.geojson' })
    const b = node('b', 'write.geojson', {
      path: 'C:\\Users\\example\\9Shift\\Outputs\\my-flow-2\\out.geojson',
    })
    const out = relativizeWriterPaths([a, b], outputsDir)
    expect(out[0]).toBe(a)
    expect(out[1]).toBe(b)
  })

  test('leaves relative, variable and non-writer params alone', () => {
    const rel = node('r', 'write.geojson', { path: 'out.geojson' })
    const varp = node('v', 'write.geojson', { path: '${output_dir}/out.geojson' })
    const read = node('rd', 'read.csv', {
      path: 'C:\\Users\\example\\9Shift\\Outputs\\my-flow\\in.csv',
    })
    expect(relativizeWriterPaths([rel, varp, read], outputsDir)).toEqual([rel, varp, read])
  })

  test('is a no-op without an outputs dir and does not mutate inputs', () => {
    const w = node('w', 'write.geojson', {
      path: 'C:\\Users\\example\\9Shift\\Outputs\\my-flow\\x.geojson',
    })
    expect(relativizeWriterPaths([w], null)).toEqual([w])
    relativizeWriterPaths([w], outputsDir)
    expect(w.data.params.path).toBe('C:\\Users\\example\\9Shift\\Outputs\\my-flow\\x.geojson')
  })
})
