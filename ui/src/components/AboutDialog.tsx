import * as Dialog from '@radix-ui/react-dialog'
import {
  APP_NAME,
  APP_VERSION,
  AUTHOR_NAME,
  PROJECT_REPO_URL,
} from '../workflow/about'

/**
 * About dialog: what 9Shift does, how it works, credits, and version.
 * Built on Radix Dialog primitives (focus trap, Escape, scroll lock,
 * aria) and styled entirely with our own tokens - no library look.
 */
export function AboutDialog({ onClose }: { onClose: () => void }) {
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="about-backdrop">
          <Dialog.Content className="about-dialog" aria-describedby={undefined}>
            <div className="wizard__head">
              <div>
                <Dialog.Title asChild>
                  <h2 className="wizard__title">
                    About {APP_NAME} <span className="field__hint">v{APP_VERSION}</span>
                  </h2>
                </Dialog.Title>
                <p className="wizard__sub">NG911 Transformer</p>
              </div>
              <Dialog.Close asChild>
                <button
                  type="button"
                  className="btn btn--ghost"
                  aria-label="Close about"
                >
                  Close
                </button>
              </Dialog.Close>
            </div>

            <div className="wizard__body about__body">
              <p className="about__lead">
                9Shift turns rough municipal GIS and tabular data into Canadian
                NG911 datasets that are ready to deliver to your carrier. It
                follows the NENA-STA-006.3-2026 data model (Canadian profile)
                and writes both a File Geodatabase and a GeoPackage, zipped
                together for the Bell or TELUS portal.
              </p>

              <h3 className="about__h">How it works</h3>
              <ol className="about__steps">
                <li>
                  <strong>Transform.</strong> Pick your carrier and agency,
                  choose a layer and a source (a file, or a live ArcGIS service
                  URL), then map your fields. 9Shift suggests matches, converts
                  values to the NENA domains, and fills in derived values such
                  as parity, parsed address components, and NGUIDs for you.
                </li>
                <li>
                  <strong>Package.</strong> Run the transform and download the
                  FGDB plus GeoPackage zip, with a snapshot manifest saved for
                  later delta updates.
                </li>
                <li>
                  <strong>Validate.</strong> A separate step that checks the
                  finished output the way a carrier would, using Critical,
                  Severe, and Warning severities from the Bell and TELUS
                  requirement tables.
                </li>
              </ol>

              <h3 className="about__h">Standards</h3>
              <p>
                Data model: NENA-STA-006.3-2026, Canadian profile. Validation
                checks follow the Bell and TELUS severity tables, plus NSGIC
                recommended checks (fishbone, range continuity, and point-side)
                ported from the Frontenac NG911 Data Auditor.
              </p>

              <h3 className="about__h">Credits</h3>
              <p>
                Maintained by: <strong>{AUTHOR_NAME}</strong>
              </p>
              <p>
                Project repo:{' '}
                <a href={PROJECT_REPO_URL} target="_blank" rel="noreferrer">
                  github.com/A-Charvin/9Shift
                </a>
              </p>

              <p className="about__foot">
                Version {APP_VERSION} (pre-production pilot). Built with Python,
                DuckDB, FastAPI, and React.
              </p>
              <p className="about__made">Made with ♥ in Frontenac County.</p>
            </div>
          </Dialog.Content>
        </Dialog.Overlay>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
