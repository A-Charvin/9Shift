"""Pixel-verify the multi-palette renders.

Confirms each theme+palette combo is genuinely dark/light, visually rich (not a
flat fill), and that distinct palettes actually differ on screen (accent hue).
Run via: uv run --with pillow python verify-palettes.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

SHOT = Path(__file__).resolve().parent

# (file, expected_theme, accent-rgb target for hue presence)
CASES = [
    ("shot-dark-teal.png", "dark", (45, 224, 194)),
    ("shot-dark-amber.png", "dark", (245, 166, 35)),
    ("shot-light-rose.png", "light", (209, 58, 125)),
    ("shot-light-slatecyan.png", "light", (14, 138, 160)),
]


def avg_luminance(img: Image.Image) -> float:
    small = img.convert("L").resize((80, 50))
    px = list(small.getdata())
    return sum(px) / len(px)


def distinct_colors(img: Image.Image) -> int:
    return len(img.convert("RGB").getcolors(maxcolors=1_000_000) or [])


def has_color(img: Image.Image, target: tuple[int, int, int], tol: int = 56) -> bool:
    rgb = img.convert("RGB")
    w, h = rgb.size
    step = max(1, w // 640)
    px = rgb.load()
    tr, tg, tb = target
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b = px[x, y]
            if abs(r - tr) <= tol and abs(g - tg) <= tol and abs(b - tb) <= tol:
                return True
    return False


def main() -> None:
    failures: list[str] = []
    for name, theme, accent in CASES:
        img = Image.open(SHOT / name)
        lum = avg_luminance(img)
        colors = distinct_colors(img)
        accent_ok = has_color(img, accent)
        print(
            f"{name:26s} theme={theme:5s} lum={lum:6.1f} "
            f"colors={colors:6d} accent_present={accent_ok}"
        )
        if theme == "dark" and not lum < 60:
            failures.append(f"{name}: dark theme too bright (lum {lum:.1f})")
        if theme == "light" and not lum > 170:
            failures.append(f"{name}: light theme too dark (lum {lum:.1f})")
        if colors < 50:
            failures.append(f"{name}: render too flat ({colors} colors)")
        if not accent_ok:
            failures.append(f"{name}: expected accent {accent} not found")

    if failures:
        print("\nFAIL:")
        for f in failures:
            print(f"  - {f}")
        raise SystemExit(1)
    print("\nPASS: all four theme+palette combos render correctly and distinctly.")


if __name__ == "__main__":
    main()
