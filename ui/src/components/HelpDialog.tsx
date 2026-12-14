import * as Dialog from '@radix-ui/react-dialog'
import { useEffect, useRef, useState } from 'react'
import { fetchGuideFigure, fetchGuidePage, fetchGuidePages, type GuidePage } from '../api'
import { parseMarkdown, type Block, type Inline } from '../workflow/markdown'

/** Inline Markdown spans (code, strong, links) as React elements. */
function InlineSpans({
  spans,
  onNavigate,
}: {
  spans: Inline[]
  onNavigate: (id: string) => void
}) {
  return (
    <>
      {spans.map((span, index) => {
        if (span.kind === 'code') return <code key={index}>{span.text}</code>
        if (span.kind === 'strong') return <strong key={index}>{span.text}</strong>
        if (span.kind === 'link') {
          // Links between guide pages navigate inside the dialog; only real
          // external links open a new tab.
          const page = /^(?:\.\/)?([A-Za-z0-9_-]+)\.md(?:#.*)?$/.exec(span.href)?.[1]
          if (page) {
            return (
              <a
                key={index}
                href={span.href}
                onClick={(e) => {
                  e.preventDefault()
                  onNavigate(page)
                }}
              >
                {span.text}
              </a>
            )
          }
          return (
            <a key={index} href={span.href} target="_blank" rel="noreferrer">
              {span.text}
            </a>
          )
        }
        return <span key={index}>{span.text}</span>
      })}
    </>
  )
}

/** An inline-SVG guide figure: injected so it inherits the theme's colors. */
function GuideFigure({ src, alt }: { src: string; alt: string }) {
  const [svg, setSvg] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    fetchGuideFigure(src)
      .then((text) => {
        if (alive) setSvg(text)
      })
      .catch(() => {
        if (alive) setFailed(true)
      })
    return () => {
      alive = false
    }
  }, [src])
  if (failed) return <p className="field__hint">{alt}</p>
  if (svg === null) return <p className="field__hint">Loading figure…</p>
  return (
    <figure className="help__figure">
      {/* Our own shipped SVG (docs/guide/figures) - inline so currentColor
          and the theme tokens apply. */}
      <div
        className="help__figureart"
        role="img"
        aria-label={alt}
        // eslint-disable-next-line react/no-danger -- trusted, shipped SVG
        dangerouslySetInnerHTML={{ __html: svg }}
      />
      {alt && <figcaption>{alt}</figcaption>}
    </figure>
  )
}

function BlockView({
  block,
  onNavigate,
}: {
  block: Block
  onNavigate: (id: string) => void
}) {  if (block.kind === 'heading') {
    const Tag = block.level <= 1 ? 'h2' : block.level === 2 ? 'h3' : 'h4'
    return (
      <Tag className="help__h">
        <InlineSpans spans={block.spans} onNavigate={onNavigate} />
      </Tag>
    )
  }
  if (block.kind === 'paragraph') {
    return (
      <p>
        <InlineSpans spans={block.spans} onNavigate={onNavigate} />
      </p>
    )
  }
  if (block.kind === 'code') {
    return (
      <pre className="help__code">
        <code>{block.text}</code>
      </pre>
    )
  }
  if (block.kind === 'list') {
    const List = block.ordered ? 'ol' : 'ul'
    return (
      <List className="help__list">
        {block.items.map((item, index) => (
          <li key={index}>
            <InlineSpans spans={item} onNavigate={onNavigate} />
          </li>
        ))}
      </List>
    )
  }
  if (block.kind === 'image') {
    return <GuideFigure src={block.src} alt={block.alt} />
  }
  return (
    <div className="help__tablewrap">
      <table className="wizard__table">
        <thead>
          <tr>
            {block.header.map((cell, index) => (
              <th key={index}>
                <InlineSpans spans={cell} onNavigate={onNavigate} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex}>
                  <InlineSpans spans={cell} onNavigate={onNavigate} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** In-app user guide: the Markdown pages under docs/guide served by the API. */
export function HelpDialog({ onClose }: { onClose: () => void }) {
  const [pages, setPages] = useState<GuidePage[]>([])
  const [query, setQuery] = useState('')
  const [active, setActive] = useState<string | null>(null)
  const [blocks, setBlocks] = useState<Block[]>([])
  const [error, setError] = useState<string | null>(null)
  const contentRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    let alive = true
    fetchGuidePages()
      .then((res) => {
        if (!alive) return
        setPages(res.pages)
        setActive((current) => current ?? res.pages[0]?.id ?? null)
      })
      .catch(() => {
        if (alive) setError('Could not load the guide.')
      })
    return () => {
      alive = false
    }
  }, [])

  useEffect(() => {
    // Each guide page opens at the top, not where the previous one ended.
    contentRef.current?.scrollTo({ top: 0 })
    if (!active) return
    let alive = true
    fetchGuidePage(active)
      .then((res) => {
        if (alive) setBlocks(parseMarkdown(res.markdown))
      })
      .catch(() => {
        if (!alive) return
        setBlocks([])
        setError('Could not load that page.')
      })
    return () => {
      alive = false
    }
  }, [active])

  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="help-backdrop">
          <Dialog.Content className="help-dialog" aria-describedby={undefined}>
            <div className="wizard__head">
              <Dialog.Title asChild>
                <h2 className="wizard__title">User guide</h2>
              </Dialog.Title>
              <Dialog.Close asChild>
                <button type="button" className="btn btn--ghost" aria-label="Close the guide">
                  Close
                </button>
              </Dialog.Close>
            </div>
            <div className="help__layout">
              <nav className="help__nav" aria-label="Guide pages">
                <input
                  type="search"
                  className="field__input help__search"
                  placeholder="Search pages…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  aria-label="Search the guide"
                />
                {pages
                  .filter(
                    (page) =>
                      !query.trim() ||
                      page.title.toLowerCase().includes(query.trim().toLowerCase()),
                  )
                  .map((page) => (
                  <button
                    key={page.id}
                    type="button"
                    className={
                      page.id === active ? 'help__navitem help__navitem--active' : 'help__navitem'
                    }
                    onClick={() => {
                      setError(null)
                      setActive(page.id)
                    }}
                  >
                    {page.title}
                  </button>
                ))}
              </nav>
              <div className="help__content" ref={contentRef}>
                {error && <p className="wizard__error">{error}</p>}
                {blocks.map((block, index) => (
                  <BlockView
                    key={index}
                    block={block}
                    onNavigate={(id) => {
                      setError(null)
                      setActive(id)
                    }}
                  />
                ))}
              </div>
            </div>
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
