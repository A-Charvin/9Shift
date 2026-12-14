import { useCallback, useEffect, useState } from 'react'
import {
  createFolder,
  listDrives,
  listFiles,
  type FsDrive,
  type FsListing,
} from '../api'
import { IconChevronLeft, IconFile, IconFolder, IconPlus } from './Icons'
import { joinUiPath, matchingExtension } from '../workflow/runGraph'

interface FileBrowserProps {
  /** `open` picks an existing file; `save` chooses a destination name. */
  mode?: 'open' | 'save'
  /** Folder to start in (the flow outputs folder for writers). */
  initialPath?: string
  /** Accepted file endings for save mode, e.g. `['.geojson', '.json']`. */
  extensions?: string[]
  /** Folder endings that are datasets, selectable in open mode (default `.gdb`). */
  selectableDirExtensions?: string[]
  /** Placeholder shown in the save name box, extension included. */
  defaultName?: string
  onCancel: () => void
  onSelect: (path: string) => void
}

/** A simple, friendly file picker that browses the computer's folders.
 *
 * Mount this only while open (the parent renders it conditionally). Written for
 * non-technical users: a plain title, an Up button, and folders/files listed
 * with clear icons. In `open` mode selecting a file hands its full path back
 * to the caller (the engine reads files by path on this computer).
 *
 * In `save` mode the dialog instead chooses where a NEW file goes: navigate
 * to a folder (creating one with New folder if needed), type a name --
 * the writer's default ending is appended when none is typed, and a wrong
 * ending is refused in the dialog rather than discovered after the run --
 * then Save hands back the full destination path.
 */
export function FileBrowser({
  mode = 'open',
  initialPath,
  extensions,
  selectableDirExtensions,
  defaultName,
  onCancel,
  onSelect,
}: FileBrowserProps) {
  const [listing, setListing] = useState<FsListing | null>(null)
  const [drives, setDrives] = useState<FsDrive[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const [sort, setSort] = useState<'name' | 'recent'>('name')
  const [pathInput, setPathInput] = useState(initialPath ?? '')
  const [fileName, setFileName] = useState('')
  const [extChoice, setExtChoice] = useState(() => extensions?.[0] ?? '')
  const [dialogError, setDialogError] = useState<string | null>(null)
  const [newFolderOpen, setNewFolderOpen] = useState(false)
  const [newFolderName, setNewFolderName] = useState('')
  const [folderBusy, setFolderBusy] = useState(false)

  const load = useCallback((path?: string) => {
    setLoading(true)
    setError(null)
    listFiles(path)
      .then((res) => {
        setListing(res)
        setPathInput(res.path)
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLoading(false))
  }, [])

  // Load the initial folder and the drive roots once on mount (this component
  // is mounted per-open). Fetching on mount is a legitimate external-system sync.
  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect
    load(initialPath)
    listDrives()
      .then((res) => setDrives(res.roots))
      .catch(() => setDrives([]))
  }, [load, initialPath])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCancel()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onCancel])

  const q = filter.trim().toLowerCase()
  const sorted = <T extends { name: string; modified?: number }>(entries: T[]): T[] =>
    [...entries].sort(
      sort === 'recent'
        ? (a, b) => (b.modified ?? 0) - (a.modified ?? 0) || a.name.localeCompare(b.name)
        : (a, b) => a.name.localeCompare(b.name),
    )
  const dirs = sorted(listing?.dirs.filter((d) => !q || d.name.toLowerCase().includes(q)) ?? [])
  const files = sorted(
    listing?.files.filter(
      (f) => !q || f.name.toLowerCase().includes(q) || (f.ext ?? '').includes(q),
    ) ?? [],
  )

  const saveMode = mode === 'save'
  const title = saveMode ? 'Choose where to save' : 'Choose a file'
  // A File Geodatabase is a folder - in open mode it is a dataset to select,
  // not a place to descend into (the path bar still allows going inside).
  const datasetEndings = selectableDirExtensions ?? ['.gdb']
  const isDatasetDir = (name: string) =>
    !saveMode &&
    datasetEndings.some((ext) => name.toLowerCase().endsWith(ext.toLowerCase()))

  const pickFile = (path: string, name: string, ext: string | undefined) => {
    if (!saveMode) {
      onSelect(path)
      return
    }
    // Save mode: clicking an existing file adopts its name for overwriting.
    setFileName(name)
    setDialogError(null)
    if (ext && extensions?.includes(ext)) setExtChoice(ext)
  }

  const submitSave = () => {
    if (!listing) return
    const typed = fileName.trim() || (defaultName ?? '')
    if (!typed) {
      setDialogError('Type a file name first.')
      return
    }
    // Longest accepted ending wins, so compound endings (`.nineshift.json`
    // for flow Export) are recognised instead of reading as plain `.json`.
    const matched = matchingExtension(typed, extensions)
    const ending = fileEnding(typed)
    if (!matched && ending && extensions && extensions.length > 0) {
      setDialogError(
        `That ending (${ending}) is not accepted here. Use ${extensions.join(', ')}.`,
      )
      return
    }
    const effective = matched ? typed : typed + (extChoice || extensions?.[0] || '')
    onSelect(joinUiPath(listing.path, effective))
  }

  const submitFolder = () => {
    if (!listing || !newFolderName.trim() || folderBusy) return
    setFolderBusy(true)
    setDialogError(null)
    createFolder(listing.path, newFolderName.trim())
      .then((res) => {
        setNewFolderOpen(false)
        setNewFolderName('')
        load(res.path)
      })
      .catch((err: unknown) =>
        setDialogError(err instanceof Error ? err.message : 'Could not create that folder.'),
      )
      .finally(() => setFolderBusy(false))
  }

  return (
    <div className="modal" role="presentation" onMouseDown={onCancel}>
      <div
        className="modal__dialog browser"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="browser__head">
          <h2 className="browser__title">{title}</h2>
        </div>

        <div className="browser__bar">
          <button
            type="button"
            className="btn btn--ghost browser__up"
            onClick={() => listing?.parent && load(listing.parent)}
            disabled={!listing?.parent}
            title="Go up one folder"
            aria-label="Go up one folder"
          >
            <IconChevronLeft size={16} />
            <span>Up</span>
          </button>
          <input
            type="search"
            className="browser__filter"
            placeholder="Filter by name..."
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            aria-label="Filter by name"
          />
          <select
            className="browser__sort"
            value={sort}
            onChange={(e) => setSort(e.target.value === 'recent' ? 'recent' : 'name')}
            aria-label="Sort by"
          >
            <option value="name">Name</option>
            <option value="recent">Newest first</option>
          </select>
        </div>

        {drives.length > 0 && (
          <div className="browser__drives" aria-label="Drives">
            <span className="browser__drives-label">This PC</span>
            {drives.map((d) => (
              <button
                key={d.path}
                type="button"
                className="browser__drive"
                data-active={listing?.path === d.path}
                onClick={() => load(d.path)}
                title={d.path}
              >
                <IconFolder size={14} />
                <span>{d.name}</span>
              </button>
            ))}
          </div>
        )}

        <div className="browser__pathbar">
          <input
            type="text"
            className="browser__pathinput"
            value={pathInput}
            onChange={(e) => setPathInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                load(pathInput.trim())
              }
            }}
            aria-label="Folder path"
            spellCheck={false}
          />
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => load(pathInput.trim())}
            disabled={!pathInput.trim()}
          >
            Go
          </button>
        </div>

        <div className="browser__list">
          {loading && <p className="browser__hint">Loading...</p>}
          {error && <p className="browser__hint browser__hint--error">{error}</p>}

          {!loading && !error && (
            <>
              {dirs.map((d) => (
                <button
                  key={d.path}
                  type="button"
                  className={
                    isDatasetDir(d.name)
                      ? 'browser__row browser__row--dir browser__row--dataset'
                      : 'browser__row browser__row--dir'
                  }
                  onClick={() => (isDatasetDir(d.name) ? onSelect(d.path) : load(d.path))}
                  title={
                    isDatasetDir(d.name)
                      ? `${d.path} - select this geodatabase`
                      : d.path
                  }
                >
                  <span className="browser__row-icon" aria-hidden="true">
                    <IconFolder size={17} />
                  </span>
                  <span className="browser__row-name">{d.name}</span>
                  {isDatasetDir(d.name) && (
                    <span className="browser__row-tag">geodatabase</span>
                  )}
                </button>
              ))}
              {files.map((f) => (
                <button
                  key={f.path}
                  type="button"
                  className="browser__row browser__row--file"
                  onClick={() => pickFile(f.path, f.name, f.ext)}
                  title={f.path}
                >
                  <span className="browser__row-icon" aria-hidden="true">
                    <IconFile size={17} />
                  </span>
                  <span className="browser__row-name">{f.name}</span>
                </button>
              ))}
              {dirs.length === 0 && files.length === 0 && (
                <p className="browser__hint">
                  {q ? 'Nothing matches that filter.' : 'This folder is empty.'}
                </p>
              )}
            </>
          )}
        </div>

        {saveMode ? (
          <div className="browser__foot browser__foot--save">
            <div className="browser__savebar">
              <input
                type="text"
                className="browser__filename"
                placeholder={defaultName ?? 'File name'}
                value={fileName}
                onChange={(e) => {
                  setFileName(e.target.value)
                  setDialogError(null)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    submitSave()
                  }
                }}
                aria-label="File name"
              />
              {extensions && extensions.length > 1 && (
                <select
                  className="browser__ext"
                  value={extChoice}
                  onChange={(e) => setExtChoice(e.target.value)}
                  aria-label="File ending"
                >
                  {extensions.map((ext) => (
                    <option key={ext} value={ext}>
                      {ext}
                    </option>
                  ))}
                </select>
              )}
            </div>
            {dialogError && (
              <p className="browser__save-error" role="alert">
                {dialogError}
              </p>
            )}
            {newFolderOpen ? (
              <div className="browser__newfolder">
                <input
                  type="text"
                  className="browser__filename"
                  placeholder="New folder name"
                  value={newFolderName}
                  autoFocus
                  onChange={(e) => setNewFolderName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      submitFolder()
                    }
                  }}
                  aria-label="New folder name"
                />
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={submitFolder}
                  disabled={folderBusy || !newFolderName.trim()}
                >
                  Create folder
                </button>
                <button
                  type="button"
                  className="btn btn--ghost"
                  onClick={() => setNewFolderOpen(false)}
                >
                  Cancel
                </button>
              </div>
            ) : (
              <div className="browser__actions">
                <button
                  type="button"
                  className="btn btn--ghost"
                  onClick={() => setNewFolderOpen(true)}
                >
                  <IconPlus size={14} />
                  <span>New folder</span>
                </button>
                <span className="browser__spacer" />
                <button type="button" className="btn btn--ghost browser__cancel" onClick={onCancel}>
                  Cancel
                </button>
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={submitSave}
                  disabled={!listing}
                >
                  Save here
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="browser__foot">
            <button type="button" className="btn btn--ghost browser__cancel" onClick={onCancel}>
              Cancel
            </button>
          </div>
        )}
      </div>
    </div>
  )
}

/** The ending of a file name (with dot, lowercase), or '' when there is none. */
function fileEnding(name: string): string {
  const base = name.split(/[\\/]/).pop() ?? name
  const dot = base.lastIndexOf('.')
  return dot > 0 ? base.slice(dot).toLowerCase() : ''
}
