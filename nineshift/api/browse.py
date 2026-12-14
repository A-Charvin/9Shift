"""Filesystem browsing + CSV peek endpoints for the 9Shift UI.

Two capabilities the inspector needs when editing file-based nodes:

``GET /system/fs/list``    - list directories/files on the *server* filesystem so
                             the UI can offer a real "browse" dialog. (A browser
                             ``<input type=file>`` hands back a File, not the
                             absolute path the engine reads, so browsing must be
                             server-side for this local app.)

``GET /schema/peek``       - run the engine's cached ``peek_csv`` so the UI can
                             auto-detect a picked file's delimiter and columns
                             (and suggest X/Y geometry fields).

``GET /flows/list``        - list saved flows in the user's flow
                             directory, so "Open" shows a friendly list instead
                             of making the user hunt through folders.

``GET /flows/read``        - read one saved flow's text.

``POST /flows/save``       - write a flow to disk under a chosen name.

``DELETE /flows``          - remove a saved flow.
``POST /system/fs/mkdir``   -- create a folder for the save dialog.
``GET  /system/fs/outputs`` -- this flow's output folder (created).
``GET  /system/fs/exists``  -- does a path exist (overwrite warnings)?
``POST /system/fs/write-text`` -- save exported text at a chosen path.
``POST /system/fs/reveal``  -- select a file in the OS file manager.

Trust model: this is a local, single-user app whose backend runs on the
user's own machine (the same way it already executes local file I/O for nodes).
The browse endpoint therefore exposes the local filesystem by design - it is
CORS-locked to the dev origin in ``main.py`` and is never meant to be hosted on
a shared network.
"""

from __future__ import annotations

import os
import subprocess
import sys

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from nineshift.engine.paths import flow_outputs_dir, sanitize_flow_segment
from nineshift.engine.peek_cache import peek_csv

__all__ = ["router", "suggest_geometry_fields", "flows_dir"]

router = APIRouter(tags=["browse"])

#: Where saved flows live. Overridable so tests never touch the real one.
FLOWS_ENV_VAR = "NINESHIFT_FLOWS_DIR"
FLOWS_SUFFIX = ".nineshift.json"


def flows_dir() -> str:
    """The directory saved flows are read from and written to."""
    override = os.environ.get(FLOWS_ENV_VAR)
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), "9Shift", "Flows")


def _safe_name(name: str) -> str:
    """Reduce a user-supplied name to a flow-relative path inside the flows dir.

    Subfolders are allowed (the Save dialog has an optional folder field):
    separators split the name into segments, empty and traversal segments
    are dropped, and the caller verifies the joined path stays under the
    flows directory. The ``.nineshift.json`` suffix is added when missing.
    """
    segments: list[str] = []
    for segment in name.strip().replace("\\", "/").split("/"):
        segment = segment.strip()
        if not segment or segment in {".", ".."}:
            continue
        segments.append(segment)
    if not segments:
        raise HTTPException(status_code=400, detail="Please give the flow a name.")
    rel = "/".join(segments)
    return rel if rel.endswith(FLOWS_SUFFIX) else rel + FLOWS_SUFFIX


@router.get("/flows/list")
def list_flows() -> dict[str, object]:
    """List saved flows (newest first) for the Open dialog.

    Walks subfolders too, so a flow saved as ``proj/my flow`` is listed with
    that relative name; reading and deleting still go by absolute path.
    """
    directory = flows_dir()
    if not os.path.isdir(directory):
        return {"path": directory, "items": []}

    items: list[dict[str, object]] = []
    for root, _dirs, files in os.walk(directory):
        for filename in files:
            if not filename.endswith(FLOWS_SUFFIX):
                continue
            full = os.path.join(root, filename)
            try:
                stat = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, directory).replace(os.sep, "/")
            items.append(
                {
                    "name": rel[: -len(FLOWS_SUFFIX)],
                    "path": full,
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }
            )
    items.sort(key=lambda i: float(str(i["modified"])), reverse=True)
    return {"path": directory, "items": items}


@router.get("/flows/read")
def read_flow(
    path: str = Query(..., description="Absolute path to a flow file."),
) -> dict[str, object]:
    """Return one flow's JSON text so the UI can load it."""
    target = os.path.abspath(path)
    if not os.path.isfile(target):
        raise HTTPException(status_code=404, detail=f"Flow not found: {target}")
    try:
        text = open(target, encoding="utf-8").read()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Could not read that file: {exc}") from exc
    return {"path": target, "text": text}


class SaveFlowRequest(BaseModel):
    """A flow to persist. ``text`` is the serialized JSON document."""

    name: str = Field(..., description="Flow name, without the extension.")
    text: str = Field(..., description="Serialized flow JSON.")


@router.post("/flows/save")
def save_flow(request: SaveFlowRequest) -> dict[str, object]:
    """Write a flow into the flows directory, creating named subfolders."""
    directory = flows_dir()
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not create {directory}: {exc}") from exc

    target = os.path.abspath(os.path.join(directory, _safe_name(request.name)))
    if target != directory and not target.startswith(directory + os.sep):
        raise HTTPException(status_code=400, detail="That name escapes your flow folder.")
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(request.text)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Could not save the flow: {exc}") from exc
    return {"path": target, "name": request.name}


@router.delete("/flows")
def delete_flow(
    path: str = Query(..., description="Absolute path to a flow file."),
) -> dict[str, object]:
    """Delete a saved flow. Confined to the flows directory."""
    directory = os.path.abspath(flows_dir())
    target = os.path.abspath(path)
    if os.path.commonpath([directory, target]) != directory:
        raise HTTPException(status_code=400, detail="That file is outside your flow folder.")
    if not os.path.isfile(target):
        raise HTTPException(status_code=404, detail=f"Flow not found: {target}")
    try:
        os.remove(target)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Could not delete that file: {exc}") from exc
    return {"path": target, "deleted": True}


@router.get("/system/fs/drives")
def list_drives() -> dict[str, object]:
    """List the drive roots on this machine (Windows) or the filesystem root.

    The browser needs somewhere to start other than the home directory: on
    Windows that is the set of drive letters (C:, D:, …); elsewhere it is "/".
    Only drives that actually exist are returned, so a disconnected USB or an
    empty card slot never shows up as a dead entry.
    """
    import string

    roots: list[dict[str, str]] = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if os.path.exists(root):
                roots.append({"name": f"{letter}:", "path": root})
    else:
        roots.append({"name": "Root", "path": "/"})
    return {"roots": roots}


@router.get("/system/fs/list")
def list_dir(
    path: str | None = Query(default=None, description="Absolute directory to list."),
    show_hidden: bool = Query(default=False),
) -> dict[str, object]:
    """List one directory's entries (dirs first, then files, alpha-sorted)."""
    target = os.path.abspath(path) if path else os.path.expanduser("~")
    if not os.path.exists(target):
        raise HTTPException(status_code=404, detail=f"Path not found: {target}")
    if not os.path.isdir(target):
        raise HTTPException(status_code=400, detail=f"Not a directory: {target}")

    dirs: list[dict[str, object]] = []
    files: list[dict[str, object]] = []
    with os.scandir(target) as it:
        for entry in it:
            if not show_hidden and entry.name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            try:
                stat = entry.stat()
            except OSError:
                stat = None
            item: dict[str, object] = {
                "name": entry.name,
                "path": entry.path,
                "is_dir": is_dir,
                # Newest-first sorting in the picker needs the timestamp.
                "modified": stat.st_mtime if stat is not None else 0,
            }
            if not is_dir:
                item["size"] = stat.st_size if stat is not None else 0
                item["ext"] = os.path.splitext(entry.name)[1].lower()
            (dirs if is_dir else files).append(item)

    key = lambda d: str(d["name"]).lower()  # noqa: E731
    dirs.sort(key=key)
    files.sort(key=key)

    parent = os.path.dirname(target)
    return {
        "path": target,
        "parent": None if parent == target else parent,
        "dirs": dirs,
        "files": files,
    }


class MkdirRequest(BaseModel):
    """A folder to create inside an existing browsed directory."""

    parent: str = Field(..., description="Absolute parent directory.")
    name: str = Field(..., description="Single folder name (no separators).")


@router.post("/system/fs/mkdir")
def mkdir(request: MkdirRequest) -> dict[str, object]:
    """Create one folder inside ``parent`` for the save dialog's New folder.

    Same local trust model as ``/system/fs/list`` and the writers themselves
    (this backend already writes files wherever a node says): the parent is
    a directory the user is already browsing, and the name is a single
    segment -- no separators, no traversal -- so this cannot be aimed at an
    arbitrary path by a crafted name.
    """
    name = request.name.strip()
    if (
        not name
        or name in {".", ".."}
        or "/" in name
        or chr(92) in name
        or chr(0) in name
    ):
        raise HTTPException(
            status_code=400, detail="Folder name must be one name, without separators."
        )
    parent = os.path.abspath(request.parent)
    if not os.path.isdir(parent):
        raise HTTPException(status_code=400, detail=f"Folder not found: {parent}")
    target = os.path.join(parent, name)
    if os.path.isfile(target):
        raise HTTPException(
            status_code=400, detail=f"There is already a file called {name!r}."
        )
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail=f"Could not create the folder: {exc}"
        ) from exc
    return {"path": target}


@router.get("/system/fs/outputs")
def outputs_dir(flow: str | None = Query(default=None)) -> dict[str, object]:
    """This flow's output folder under ``~/9Shift/Outputs``, created on use.

    The save dialog starts here, and bare relative output names land here by
    way of the ``${output_dir}`` workflow variable. The per-flow subfolder
    keeps two flows that both write ``people.geojson`` from colliding.
    """
    directory = flow_outputs_dir(flow)
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail=f"Could not create {directory}: {exc}"
        ) from exc
    return {"path": directory, "flow": sanitize_flow_segment(flow)}


@router.get("/system/fs/exists")
def path_exists(
    path: str = Query(..., description="Absolute path to check."),
) -> dict[str, object]:
    """Whether a path exists -- used to warn before overwriting an output."""
    target = os.path.abspath(path)
    return {
        "path": target,
        "exists": os.path.exists(target),
        "is_dir": os.path.isdir(target),
    }


class WriteTextRequest(BaseModel):
    """Text to save at an absolute path (flow Export)."""

    path: str = Field(..., description="Absolute destination file path.")
    text: str = Field(..., description="File contents (UTF-8).")


@router.post("/system/fs/write-text")
def write_text(request: WriteTextRequest) -> dict[str, object]:
    """Write exported text to a path chosen in the save dialog.

    Same rules as the writers: the folder must already exist (the dialog
    navigates real folders and can create one first), and a folder path is
    refused rather than overwritten.
    """
    target = os.path.abspath(request.path)
    parent = os.path.dirname(target)
    if not parent or not os.path.isdir(parent):
        raise HTTPException(status_code=400, detail=f"Folder does not exist: {parent}")
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail=f"That path is a folder: {target}")
    try:
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(request.text)
    except OSError as exc:
        raise HTTPException(
            status_code=400, detail=f"Could not save the file: {exc}"
        ) from exc
    return {"path": target}


class RevealRequest(BaseModel):
    """A file to select in the OS file manager (\"Show in folder\")."""

    path: str = Field(..., description="Absolute file path to reveal.")


def _reveal_in_file_manager(path: str) -> None:
    """Open the OS file manager with ``path`` selected. Raises OSError."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", f"/select,{path}"])  # noqa: S603 - fixed argv, local app
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])  # noqa: S603 - fixed argv, local app
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])  # noqa: S603 - fixed argv


@router.post("/system/fs/reveal")
def reveal(request: RevealRequest) -> dict[str, object]:
    """Select a written output in the OS file manager (\"Show in folder\")."""
    target = os.path.abspath(request.path)
    if not os.path.isfile(target):
        raise HTTPException(status_code=400, detail=f"File not found: {target}")
    try:
        _reveal_in_file_manager(target)
    except OSError as exc:
        raise HTTPException(
            status_code=500, detail=f"Could not open the file manager: {exc}"
        ) from exc
    return {"path": target}


# Field-name heuristics for suggesting X/Y (lon/lat) columns after a peek.
_LON_HINTS = frozenset({"lon", "lng", "long", "longitude", "x", "easting", "xcoord"})
_LAT_HINTS = frozenset({"lat", "latitude", "y", "northing", "ycoord"})


def suggest_geometry_fields(column_names: list[str]) -> dict[str, str | None]:
    """Best-effort X/Y field suggestions from column names (never auto-applied).

    Matching is by *token*, not substring: a column name is split on
    separators and camelCase humps, and a hint matches only a whole token.
    That keeps everyday column names out of the suggestions - ``city`` does
    not suggest ``y``, ``text`` does not suggest ``x`` - while ``site_lat``
    still finds ``lat`` and a bare ``X``/``Y`` column still matches.
    """
    tokenized = [(name, _name_tokens(name)) for name in column_names]

    def _find(hints: frozenset[str]) -> str | None:
        for original, tokens in tokenized:
            if tokens & hints:
                return original
        return None

    return {"x_field": _find(_LON_HINTS), "y_field": _find(_LAT_HINTS)}


def _name_tokens(name: str) -> frozenset[str]:
    """Lowercased word tokens of a column name: ``SiteLat`` → {site, lat}."""
    tokens: set[str] = set()
    current: list[str] = []
    prev_lower = False
    for char in name:
        if char.isalnum():
            if char.isupper() and prev_lower and current:
                tokens.add("".join(current).lower())
                current = []
            current.append(char)
            prev_lower = char.islower()
        else:
            if current:
                tokens.add("".join(current).lower())
                current = []
            prev_lower = False
    if current:
        tokens.add("".join(current).lower())
    return frozenset(tokens)


@router.get("/schema/peek")
def peek(
    path: str = Query(..., description="Absolute path to a delimited text file."),
    delimiter: str | None = Query(default=None),
) -> dict[str, object]:
    """Auto-detect a file's delimiter + columns via the engine's cached peek."""
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"File not found: {path}")
    if os.path.isdir(path):
        raise HTTPException(status_code=400, detail=f"Expected a file, got a directory: {path}")
    try:
        result = peek_csv(path, delimiter=delimiter)
    except Exception as exc:  # peek_csv already falls back; this is a last resort
        raise HTTPException(status_code=422, detail=f"Could not read file: {exc}") from exc

    columns = [f.name for f in result.fields]
    return {
        "path": result.path,
        "delimiter": result.delimiter,
        "encoding": result.encoding,
        "fields": [
            {
                "name": f.name,
                "type": getattr(f.type, "value", str(f.type)),
                "nullable": f.nullable,
            }
            for f in result.fields
        ],
        "suggestions": suggest_geometry_fields(columns),
    }
