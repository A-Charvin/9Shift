import { useRef, useState } from 'react'
import { evalNg911Expression } from '../api'

interface SourceField {
  name: string
  type: string
}

interface ExpressionEditorProps {
  target: string
  value: string
  fields: SourceField[]
  sampleRows: Record<string, unknown>[]
  onChange: (next: string) => void
}

/** Snippets that cover the common mapping conditions (click to insert). */
const SNIPPETS: { label: string; insert: string }[] = [
  { label: 'CASE WHEN', insert: 'CASE WHEN  THEN  ELSE  END' },
  { label: 'AND', insert: ' AND ' },
  { label: 'OR', insert: ' OR ' },
  { label: 'IS NULL', insert: ' IS NULL' },
  { label: 'IS NOT NULL', insert: ' IS NOT NULL' },
  { label: 'IN ()', insert: ' IN ()' },
  { label: '=', insert: ' = ' },
  { label: '!=', insert: ' != ' },
  { label: '>', insert: ' > ' },
  { label: '<', insert: ' < ' },
  { label: 'upper()', insert: 'upper()' },
  { label: 'trim()', insert: 'trim()' },
  { label: 'coalesce()', insert: 'coalesce(, )' },
  { label: 'concat ||', insert: ' || ' },
]

/** Visual expression builder: clickable fields, their sample values and
 * condition snippets insert into the expression; a test button evaluates it
 * on the real sample rows through the engine's DuckDB. */
export function ExpressionEditor({
  target,
  value,
  fields,
  sampleRows,
  onChange,
}: ExpressionEditorProps) {
  const areaRef = useRef<HTMLTextAreaElement | null>(null)
  const [activeField, setActiveField] = useState<string | null>(null)
  const [testing, setTesting] = useState(false)
  const [testValues, setTestValues] = useState<(string | null)[] | null>(null)
  const [testError, setTestError] = useState<string | null>(null)

  const insert = (text: string) => {
    const area = areaRef.current
    const start = area?.selectionStart ?? value.length
    const end = area?.selectionEnd ?? value.length
    onChange(value.slice(0, start) + text + value.slice(end))
    requestAnimationFrame(() => {
      if (!area) return
      area.focus()
      const pos = start + text.length
      area.setSelectionRange(pos, pos)
    })
  }

  const distinctFor = (field: string): string[] => {
    const seen = new Set<string>()
    for (const row of sampleRows) {
      const v = row[field]
      if (v === null || v === undefined || String(v).trim() === '') continue
      seen.add(String(v))
      if (seen.size >= 24) break
    }
    return [...seen].sort()
  }

  const runTest = async () => {
    setTesting(true)
    setTestError(null)
    setTestValues(null)
    try {
      const res = await evalNg911Expression(value, sampleRows.slice(0, 20))
      setTestValues(res.values)
    } catch (e) {
      setTestError(e instanceof Error ? e.message : 'Could not evaluate the expression.')
    } finally {
      setTesting(false)
    }
  }

  const sampleOf = (field: string): string => {
    const v = sampleRows[0]?.[field]
    return v === null || v === undefined ? '' : String(v)
  }
  const values = activeField ? distinctFor(activeField) : []

  return (
    <div className="expr">
      <textarea
        ref={areaRef}
        className="field__input wizard__expr"
        rows={3}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={`CASE WHEN MUNICIPALITY = 'CENTRAL FRONTENAC' THEN 'ON' ELSE NULL END`}
        aria-label={`Expression for ${target}`}
      />
      <div className="expr__panels">
        <section className="expr__panel">
          <span className="expr__title">Fields - click to insert</span>
          <div className="expr__chips">
            {fields.map((f) => (
              <button key={f.name} type="button"
                className={activeField === f.name ? 'expr__chip expr__chip--active' : 'expr__chip'}
                title={sampleOf(f.name) ? `Sample: ${sampleOf(f.name)}` : f.type}
                onClick={() => { setActiveField(f.name); insert(f.name) }}>
                {f.name}
              </button>
            ))}
          </div>
        </section>
        <section className="expr__panel">
          <span className="expr__title">
            Sample values{activeField ? ` - ${activeField}` : ''}
          </span>
          {activeField ? (
            <div className="expr__chips">
              {values.map((v) => (
                <button key={v} type="button" className="expr__chip expr__chip--value"
                  onClick={() => insert(`'${v.replace(/'/g, "''")}'`)}>
                  {v}
                </button>
              ))}
              {values.length === 0 && (
                <span className="field__hint">No sample values in this field.</span>
              )}
            </div>
          ) : (
            <span className="field__hint">Pick a field above to see its values.</span>
          )}
        </section>
        <section className="expr__panel">
          <span className="expr__title">Building blocks</span>
          <div className="expr__chips">
            {SNIPPETS.map((s) => (
              <button key={s.label} type="button" className="expr__chip"
                onClick={() => insert(s.insert)}>
                {s.label}
              </button>
            ))}
          </div>
        </section>
      </div>
      <div className="expr__test">
        <button type="button" className="btn btn--outline"
          disabled={testing || !value.trim()}
          onClick={() => void runTest()}>
          {testing ? 'Testing…' : 'Test on sample rows'}
        </button>
        {testError && <span className="wizard__fitwarn">{testError}</span>}
        {testValues && testValues.length > 0 && (
          <span className="field__hint">
            Results:{' '}
            {testValues.slice(0, 8).map((v, i) => (
              <code key={`${i}-${v ?? 'null'}`} className="expr__result">
                {v ?? 'NULL'}
              </code>
            ))}
            {testValues.length > 8 ? ` +${testValues.length - 8} more` : ''}
          </span>
        )}
      </div>
    </div>
  )
}
