// Markdown parser used by the in-app user guide.
import { describe, expect, test } from 'bun:test'
import { parseInline, parseMarkdown } from '../src/workflow/markdown'

describe('parseInline', () => {
  test('splits code, strong and links', () => {
    const spans = parseInline('Use `dup` on **all** [rows](https://example.com).')
    expect(spans).toEqual([
      { kind: 'text', text: 'Use ' },
      { kind: 'code', text: 'dup' },
      { kind: 'text', text: ' on ' },
      { kind: 'strong', text: 'all' },
      { kind: 'text', text: ' ' },
      { kind: 'link', text: 'rows', href: 'https://example.com' },
      { kind: 'text', text: '.' },
    ])
  })

  test('plain text stays one span', () => {
    expect(parseInline('hello')).toEqual([{ kind: 'text', text: 'hello' }])
  })
})

describe('parseMarkdown', () => {
  test('headings, paragraphs and lists', () => {
    const blocks = parseMarkdown('# Title\n\nSome text\n\n- one\n- two\n\n1. first\n')
    expect(blocks.map((b) => b.kind)).toEqual([
      'heading',
      'paragraph',
      'list',
      'list',
    ])
    const lists = blocks.filter((b) => b.kind === 'list')
    expect(lists[0]).toMatchObject({ ordered: false, items: [[{ kind: 'text', text: 'one' }], [{ kind: 'text', text: 'two' }]] })
    expect(lists[1]).toMatchObject({ ordered: true })
  })

  test('tables and fenced code', () => {
    const blocks = parseMarkdown(
      '| A | B |\n| --- | --- |\n| 1 | 2 |\n\n```\nplain code\n```\n',
    )
    expect(blocks).toHaveLength(2)
    expect(blocks[0]).toMatchObject({ kind: 'table', rows: [[[{ kind: 'text', text: '1' }], [{ kind: 'text', text: '2' }]]] })
    expect(blocks[1]).toEqual({ kind: 'code', text: 'plain code' })
  })

  test('images become their own block', () => {
    const blocks = parseMarkdown('Text before.\n\n![Wizard flow](wizard-flow.svg)\n\nText after.\n')
    expect(blocks.map((b) => b.kind)).toEqual(['paragraph', 'image', 'paragraph'])
    expect(blocks[1]).toEqual({ kind: 'image', alt: 'Wizard flow', src: 'wizard-flow.svg' })
  })

  test('multi-line paragraphs join with spaces', () => {
    const blocks = parseMarkdown('one line\nanother line\n')
    expect(blocks[0]).toEqual({
      kind: 'paragraph',
      spans: [{ kind: 'text', text: 'one line another line' }],
    })
  })
})
