// Minimal Markdown parser for the user guide.
//
// The guide is our own trusted Markdown, so this covers exactly the subset we
// write: headings, paragraphs, flat lists, tables, fenced code and the inline
// forms `code`, **strong** and [links](url). It returns a small block model so
// the dialog renders React elements (never raw HTML).

export type Inline =
  | { kind: 'text'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'strong'; text: string }
  | { kind: 'link'; text: string; href: string }

export type Block =
  | { kind: 'heading'; level: number; spans: Inline[] }
  | { kind: 'paragraph'; spans: Inline[] }
  | { kind: 'list'; ordered: boolean; items: Inline[][] }
  | { kind: 'code'; text: string }
  | { kind: 'table'; header: Inline[][]; rows: Inline[][][] }
  | { kind: 'image'; alt: string; src: string }

const INLINE = /`([^`]+)`|\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)/g
const IMAGE = /^!\[([^\]]*)\]\(([^)]+)\)$/
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{2,}/
const LIST_ITEM = /^\s*(?:([-*])|(\d+)\.)\s+(.*)$/
const FENCE = /^\s*```/

/** Inline spans of one line (code, strong and links). */
export function parseInline(text: string): Inline[] {
  const out: Inline[] = []
  let last = 0
  for (const match of text.matchAll(INLINE)) {
    const index = match.index ?? 0
    if (index > last) out.push({ kind: 'text', text: text.slice(last, index) })
    if (match[1] !== undefined) out.push({ kind: 'code', text: match[1] })
    else if (match[2] !== undefined) out.push({ kind: 'strong', text: match[2] })
    else out.push({ kind: 'link', text: match[3], href: match[4] })
    last = index + match[0].length
  }
  if (last < text.length) out.push({ kind: 'text', text: text.slice(last) })
  return out
}

function splitRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

function isTableStart(lines: string[], index: number): boolean {
  return (
    lines[index].includes('|') &&
    index + 1 < lines.length &&
    TABLE_SEPARATOR.test(lines[index + 1])
  )
}

/** Parse the guide Markdown into renderable blocks. */
export function parseMarkdown(source: string): Block[] {
  const lines = source.replace(/\r\n?/g, '\n').split('\n')
  const blocks: Block[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i += 1
      continue
    }
    if (FENCE.test(line)) {
      const code: string[] = []
      i += 1
      while (i < lines.length && !FENCE.test(lines[i])) {
        code.push(lines[i])
        i += 1
      }
      i += 1
      blocks.push({ kind: 'code', text: code.join('\n') })
      continue
    }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line)
    if (heading) {
      blocks.push({
        kind: 'heading',
        level: heading[1].length,
        spans: parseInline(heading[2]),
      })
      i += 1
      continue
    }
    const image = IMAGE.exec(line.trim())
    if (image) {
      blocks.push({ kind: 'image', alt: image[1], src: image[2] })
      i += 1
      continue
    }
    if (isTableStart(lines, i)) {
      const header = splitRow(line).map(parseInline)
      i += 2
      const rows: Inline[][][] = []
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitRow(lines[i]).map(parseInline))
        i += 1
      }
      blocks.push({ kind: 'table', header, rows })
      continue
    }
    const item = LIST_ITEM.exec(line)
    if (item) {
      const ordered = item[2] !== undefined
      const items: Inline[][] = []
      while (i < lines.length) {
        const next = LIST_ITEM.exec(lines[i])
        if (!next || (next[2] !== undefined) !== ordered) break
        items.push(parseInline(next[3]))
        i += 1
      }
      blocks.push({ kind: 'list', ordered, items })
      continue
    }
    const paragraph: string[] = [line.trim()]
    i += 1
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^#{1,6}\s/.test(lines[i]) &&
      !FENCE.test(lines[i]) &&
      !LIST_ITEM.test(lines[i]) &&
      !IMAGE.test(lines[i].trim()) &&
      !isTableStart(lines, i)
    ) {
      paragraph.push(lines[i].trim())
      i += 1
    }
    blocks.push({ kind: 'paragraph', spans: parseInline(paragraph.join(' ')) })
  }
  return blocks
}
