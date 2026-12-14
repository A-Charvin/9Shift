"""Pixel-sanity for the Phase 4b canvas renders.

Confirms each render is genuinely dark/light, visually rich, and carries the
expected palette accent. Not a substitute for human design review - just a
guard that the canvas actually painted with the right colors.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

SHOT = Path(__file__).resolve().parent

CASES = [
    ("shot-canvas-dark-teal.png", "dark", (45, 224, 194)),
    ("shot-canvas-light-indigo.png", "light", (79, 91, 212)),
    ("shot-canvas-empty-dark.png", "dark", (45, 224, 194)),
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
            f"{name:30s} theme={theme:5s} lum={lum:6.1f} "
            f"colors={colors:6d} accent={accent_ok}"
        )
        if theme == "dark" and not lum < 70:
            failures.append(f"{name}: dark too bright ({lum:.1f})")
        if theme == "light" and not lum > 170:
            failures.append(f"{name}: light too dark ({lum:.1f})")
        if colors < 50:
            failures.append(f"{name}: too flat ({colors})")
        if not accent_ok:
            failures.append(f"{name}: accent {accent} missing")

    if failures:
        print("\nFAIL:")
        for f in failures:
            print(f"  - {f}")
        raise SystemExit(1)
    print("\nPASS: canvas renders painted correctly with the right accents.")


if __name__ == "__main__":
    main()
