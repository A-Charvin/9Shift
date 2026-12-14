import { useCallback, useEffect, useState } from 'react'
import * as Tabs from '@radix-ui/react-tabs'
import * as Tooltip from '@radix-ui/react-tooltip'
import { Ng911Wizard } from './components/Ng911Wizard'
import { Ng911Validate } from './components/Ng911Validate'
import lockupUrl from './assets/brand/9shift-lockup-horizontal.svg'
import lockupReversedUrl from './assets/brand/9shift-lockup-horizontal-reversed.svg'
import { AboutDialog } from './components/AboutDialog'
import { HelpDialog } from './components/HelpDialog'
import { HelpIcon, InfoIcon } from './components/AppIcons'
import { useRun } from './hooks/useRun'
import { APP_VERSION } from './workflow/about'
import { resolveRelativeOutputs, type EngineGraph } from './workflow/runGraph'

/**
 * 9Shift NG911 Transformer - a purpose-built shell around the guided wizard.
 *
 * The wizard is the interface: carrier/agency setup, source inputs (files
 * and live ArcGIS service URLs), tiered field mapping into NENA v3 layers,
 * preview, then FGDB + GeoPackage output packaged for the carrier portal.
 * The legacy visual-canvas editor from the Portage copy is intentionally
 * not mounted here; the engine graph API beneath the wizard is unchanged.
 */
type Theme = 'dark' | 'light'

/** Sun icon, shown in dark mode (click to switch to light). */
function SunIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
    </svg>
  )
}

/** Moon icon, shown in light mode (click to switch to dark). */
function MoonIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
    </svg>
  )
}

function initialTheme(): Theme {
  try {
    const stored = window.localStorage.getItem('nineshift-theme')
    if (stored === 'light' || stored === 'dark') return stored
  } catch {
    // Storage unavailable; fall through to the OS preference.
  }
  return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
}

export function App() {
  const { state, start } = useRun()
  const [view, setView] = useState<'transform' | 'validate'>('transform')

  // Switching modes starts at the top - the previous view's scroll offset
  // means nothing in the new one.
  useEffect(() => {
    window.scrollTo({ top: 0 })
  }, [view])
  const [showAbout, setShowAbout] = useState(false)
  const [showHelp, setShowHelp] = useState(false)
  const [theme, setTheme] = useState<Theme>(initialTheme)

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try {
      window.localStorage.setItem('nineshift-theme', theme)
    } catch {
      // Storage unavailable; the in-session toggle still applies.
    }
  }, [theme])

  const execute = useCallback(
    (graph: EngineGraph) => {
      void start(resolveRelativeOutputs(graph, 'Untitled'))
    },
    [start],
  )

  const wizardOutputs = {
    gdb: state.nodes.find((n) => n.node_type === 'write.gdb')?.output_path ?? null,
    gpkg:
      state.nodes.find((n) => n.node_type === 'write.geopackage')?.output_path ?? null,
  }

  return (
    <Tooltip.Provider delayDuration={400}>
    <div className="ngapp">
      <header className="ngapp__head">
        <span className="ngapp__brand">
          <img className="ngapp__brandimg ngapp__brandimg--rev" src={lockupReversedUrl} alt="9Shift" />
          <img className="ngapp__brandimg ngapp__brandimg--fwd" src={lockupUrl} alt="" />
        </span>
        <span className="ngapp__sub">NG911 Transformer</span>
        <span className="ngapp__spacer" />
        <Tabs.Root value={view} onValueChange={(v) => setView(v as 'transform' | 'validate')}>
          <Tabs.List className="ngapp__views" aria-label="Mode">
            <Tabs.Trigger value="transform" className="btn btn--ghost ngapp__tab">Transform</Tabs.Trigger>
            <Tabs.Trigger value="validate" className="btn btn--ghost ngapp__tab">Validate output</Tabs.Trigger>
          </Tabs.List>
        </Tabs.Root>
        <span className="ngapp__version">v{APP_VERSION}</span>
        <Tooltip.Root>
          <Tooltip.Trigger asChild>
            <button type="button" className="btn btn--icon" aria-pressed={theme === 'light'}
              aria-label={theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
              onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>
              {theme === 'light' ? <MoonIcon /> : <SunIcon />}
            </button>
          </Tooltip.Trigger>
          <Tooltip.Portal>
            <Tooltip.Content className="ui-tooltip" side="bottom">
              {theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
            </Tooltip.Content>
          </Tooltip.Portal>
        </Tooltip.Root>
        <Tooltip.Root>
          <Tooltip.Trigger asChild>
            <button type="button" className="btn btn--icon" aria-label="User guide"
              onClick={() => setShowHelp(true)}>
              <HelpIcon />
            </button>
          </Tooltip.Trigger>
          <Tooltip.Portal>
            <Tooltip.Content className="ui-tooltip" side="bottom">
              User guide
            </Tooltip.Content>
          </Tooltip.Portal>
        </Tooltip.Root>
        <Tooltip.Root>
          <Tooltip.Trigger asChild>
            <button type="button" className="btn btn--icon" aria-label="About 9Shift"
              onClick={() => setShowAbout(true)}>
              <InfoIcon />
            </button>
          </Tooltip.Trigger>
          <Tooltip.Portal>
            <Tooltip.Content className="ui-tooltip" side="bottom">
              About 9Shift
            </Tooltip.Content>
          </Tooltip.Portal>
        </Tooltip.Root>
        <span className="ngapp__status" data-phase={state.phase}>
          {state.phase === 'idle' && 'Ready'}
          {state.phase === 'starting' && 'Starting…'}
          {state.phase === 'running' && 'Transforming…'}
          {state.phase === 'success' && 'Done'}
          {state.phase === 'error' && 'Failed - see details in the wizard'}
        </span>
      </header>
      <main className="ngapp__main">
        {view === 'transform' ? (
          <Ng911Wizard
            open
            mode="page"
            onClose={() => undefined}
            onExecute={execute}
            runPhase={state.phase}
            runError={state.error}
            runOutputs={wizardOutputs}
          />
        ) : (
          <Ng911Validate onClose={() => setView('transform')} />
        )}
      </main>
      {showAbout && <AboutDialog onClose={() => setShowAbout(false)} />}
      {showHelp && <HelpDialog onClose={() => setShowHelp(false)} />}
    </div>
    </Tooltip.Provider>
  )
}
