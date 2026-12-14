"""Pixel verification for the Phase 4d run/results/panel screenshots.

Each PNG is checked against the DOM facts captured by shot.mjs at the moment of
capture (`facts-*.json`), so the checks are anchored to the real layout rather
than to guessed coordinates:

  * the results panel is actually painted at its reported rect,
  * its surface color matches the theme's panel background and differs from the
    canvas, proving it sits above the workspace,
  * the run log and preview table contain rendered content (many colors),
  * success indicators are painted in the status-green hue,
  * floating panels are fully on screen, do not overlap each other, and leave
    the outline hidden as reported.

Run from tools/shot:  python verify-run.py
Exits non-zero on the first failed shot. Prints every measured value.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

SHOT_DIR = Path(__file__).resolve().parent

SHOTS = [
    ("run-dark", "shot-run-dark.png", "facts-run-dark.json"),
    ("run-light", "shot-run-light.png", "facts-run-light.json"),
    ("panels-dark", "shot-panels-dark.png", "facts-panels-dark.json"),
    ("panels-light", "shot-panels-light.png", "facts-panels-light.json"),
]

failures: list[str] = []


def parse_rgb(value: str | None) -> tuple[int, int, int] | None:
    """'rgb(16, 21, 31)' / '#46d98a' → (16, 21, 31)."""
    if not value:
        return None
    value = value.strip()
    if value.startswith("#") and len(value) == 7:
        try:
            return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]
        except ValueError:
            return None
    inside = value[value.find("(") + 1 : value.find(")")]
    parts = [p.strip() for p in inside.split(",")[:3]]
    if len(parts) != 3:
        return None
    try:
        return tuple(int(round(float(p))) for p in parts)  # type: ignore[return-value]
    except ValueError:
        return None


def close(a: tuple[int, int, int], b: tuple[int, int, int], tol: int = 6) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def pixel(img: Image.Image, x: int, y: int) -> tuple[int, int, int]:
    return img.getpixel((int(x), int(y)))  # type: ignore[return-value]


def count_near(img: Image.Image, box: tuple[int, int, int, int], rgb, tol: int) -> int:
    """Pixels within `tol` of `rgb` inside a crop box."""
    crop = img.crop(box).convert("RGB")
    target = tuple(rgb)
    data = crop.tobytes()
    total = 0
    for i in range(0, len(data), 3):
        if (
            abs(data[i] - target[0]) <= tol
            and abs(data[i + 1] - target[1]) <= tol
            and abs(data[i + 2] - target[2]) <= tol
        ):
            total += 1
    return total


def count_greenish(img: Image.Image, box: tuple[int, int, int, int]) -> int:
    """Pixels where green clearly dominates red and blue.

    Success icons are thin, antialiased strokes, so exact-color matching is
    brittle. Green dominance survives antialiasing and works for both themes.
    """
    data = img.crop(box).convert("RGB").tobytes()
    total = 0
    for i in range(0, len(data), 3):
        r, g, b = data[i], data[i + 1], data[i + 2]
        if g - r > 25 and g - b > 15:
            total += 1
    return total


def unique_colors(img: Image.Image, box: tuple[int, int, int, int]) -> int:
    return len(img.crop(box).convert("RGB").getcolors(maxcolors=1_000_000) or [])


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)
        print(f"  FAIL  {message}")
    else:
        print(f"  ok    {message}")


def check_common(name: str, img: Image.Image, facts: dict) -> None:
    panel_bg = parse_rgb(facts.get("panelBg"))
    canvas_bg = parse_rgb(facts.get("canvasBg"))
    run_rect = facts.get("runPanelRect")

    check(img.size == (1280, 800), f"{name}: image is 1280x800 (got {img.size})")
    check(panel_bg is not None, f"{name}: panel background color was captured")
    check(canvas_bg is not None, f"{name}: canvas background color was captured")
    check(run_rect is not None, f"{name}: Run panel has a measured rect")
    if not (panel_bg and canvas_bg and run_rect):
        return

    x, y, w, h = run_rect["x"], run_rect["y"], run_rect["w"], run_rect["h"]
    check(w > 300 and h > 150, f"{name}: Run panel rect is substantial ({w}x{h})")

    # A quiet patch inside the panel body, away from the header and text.
    sample = pixel(img, x + w - 14, y + h - 14)
    check(
        close(sample, panel_bg, 10),
        f"{name}: Run panel surface matches the panel token at ({x + w - 14},{y + h - 14}) "
        f"{sample} vs {panel_bg}",
    )
    check(
        not close(sample, canvas_bg, 4),
        f"{name}: Run panel is visually distinct from the canvas ({sample} vs {canvas_bg})",
    )

    box = (x + 1, y + 1, x + w - 1, y + h - 1)
    colors = unique_colors(img, box)
    check(colors > 80, f"{name}: Run panel contains rendered content ({colors} colors)")

    # The log's success dots and green "Ran" labels.
    dot_box = (x + 8, y + 60, x + 440, y + h - 4)
    green = count_greenish(img, dot_box)
    check(green > 150, f"{name}: success-green pixels present in the run log ({green})")

    # The preview table lives on the right of the log; it is the busiest region.
    table_box = (x + 440, y + 60, x + w - 2, y + h - 2)
    table_colors = unique_colors(img, table_box)
    check(table_colors > 60, f"{name}: preview table rendered ({table_colors} colors)")

    rows = facts.get("previewFirstRow") or []
    check(bool(rows), f"{name}: preview returned rows")
    if rows:
        flat = [cell for row in rows for cell in row]
        check(
            "Geometry" in flat,
            f"{name}: geometry cells read as friendly 'Geometry' labels",
        )
        check(
            not any("bytes>" in str(cell) for cell in flat),
            f"{name}: no raw byte-count cells are shown",
        )


def check_run(name: str, facts: dict) -> None:
    layout = facts.get("panelLayout") or {}
    run_mode = (layout.get("run") or {}).get("mode")
    check(run_mode == "docked", f"{name}: Run panel is docked after a run (got {run_mode})")
    check(facts.get("edges") == 3, f"{name}: three pipeline edges rendered")
    check(facts.get("canvasNodes") == 4, f"{name}: four pipeline nodes rendered")
    check(
        facts.get("runHeadline", "").startswith("4 ran in "),
        f"{name}: headline reports the finished run ({facts.get('runHeadline')!r})",
    )
    statuses = [row.get("status") for row in facts.get("runRows") or []]
    check(statuses == ["ran"] * 4, f"{name}: every node reports 'ran' ({statuses})")


def check_panels(name: str, img: Image.Image, facts: dict) -> None:
    layout = facts.get("panelLayout") or {}
    check(facts.get("hasOutline") is False, f"{name}: workflow outline is hidden")
    check(
        (layout.get("outline") or {}).get("mode") == "hidden",
        f"{name}: persisted layout agrees the outline is hidden",
    )
    floating = facts.get("floatingPanels") or []
    check(len(floating) == 2, f"{name}: two floating windows ({len(floating)})")

    rects = {}
    for panel in floating:
        label = (panel.get("label") or "").lower()
        rect = panel.get("rect") or {}
        x, y, w, h = rect.get("x", 0), rect.get("y", 0), rect.get("w", 0), rect.get("h", 0)
        key = "run" if "run" in label else "inspector"
        rects[key] = rect
        check(x >= 0 and y >= 0, f"{name}: {key} window starts on screen ({x},{y})")
        check(
            x + w <= 1280 and y + h <= 800,
            f"{name}: {key} window is fully inside the viewport ({x + w},{y + h})",
        )
        panel_bg = parse_rgb(facts.get("panelBg"))
        if panel_bg and w and h:
            corner = pixel(img, x + w - 6, y + h - 6)
            check(
                close(corner, panel_bg, 12),
                f"{name}: {key} window is painted at its reported rect ({corner})",
            )

    if "run" in rects and "inspector" in rects:
        a, b = rects["run"], rects["inspector"]
        overlap_x = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
        overlap_y = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
        check(
            overlap_x <= 1 or overlap_y <= 1,
            f"{name}: floating Run and Inspector windows do not overlap "
            f"({overlap_x}x{overlap_y} px)",
        )


def main() -> int:
    missing = [
        name
        for name, png, facts in SHOTS
        if not (SHOT_DIR / png).exists() or not (SHOT_DIR / facts).exists()
    ]
    if missing:
        print("Missing artifacts:", ", ".join(missing))
        return 2

    for name, png_name, facts_name in SHOTS:
        print(f"\n{name}")
        img = Image.open(SHOT_DIR / png_name).convert("RGB")
        facts = json.loads((SHOT_DIR / facts_name).read_text(encoding="utf-8"))
        check_common(name, img, facts)
        if name.startswith("run"):
            check_run(name, facts)
        else:
            check_panels(name, img, facts)

    print()
    if failures:
        print(f"{len(failures)} pixel check(s) FAILED.")
        return 1
    print("All rendered-pixel checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
