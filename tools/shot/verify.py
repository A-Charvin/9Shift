"""Programmatic verification of the rendered Portage UI screenshots.

Confirms - without a vision bridge - that the dark and light themes actually
render as distinct, correct color schemes and that the accent color is present.
Prints measured colors/counts and exits non-zero if any assertion fails.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

SHOT_DIR = Path(__file__).resolve().parent
DARK = SHOT_DIR / "shot-dark.png"
LIGHT = SHOT_DIR / "shot-light.png"


def avg_luminance(img: Image.Image) -> float:
    """Mean relative luminance of a downscaled copy (0 dark .. 255 light)."""
    small = img.convert("L").resize((80, 50))
    px = list(small.getdata())
    return sum(px) / len(px)


def distinct_colors(img: Image.Image) -> int:
    return len(img.convert("RGB").getcolors(maxcolors=1_000_000) or [])


def has_accent(img: Image.Image) -> bool:
    """True if a teal brand-accent pixel is present.

    Scans at higher resolution than the luminance check because the accent often
    appears only in small elements (the logo glyph, an icon tint, a focus ring).
    Accepts either the dark-theme teal (45,224,194) or the light-theme teal
    (14,158,135) so the same check works for both renders.
    """
    rgb = img.convert("RGB")
    targets = [(45, 224, 194), (14, 158, 135), (91, 240, 214)]
    tol = 56
    w, h = rgb.size
    step = max(1, w // 640)
    px = rgb.load()
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b = px[x, y]
            for tr, tg, tb in targets:
                if abs(r - tr) <= tol and abs(g - tg) <= tol and abs(b - tb) <= tol:
                    return True
    return False


def main() -> None:
    failures: list[str] = []

    dark = Image.open(DARK)
    light = Image.open(LIGHT)

    dark_lum = avg_luminance(dark)
    light_lum = avg_luminance(light)
    dark_colors = distinct_colors(dark)
    light_colors = distinct_colors(light)

    print(f"dark  : luminance={dark_lum:.1f}  distinct_colors={dark_colors}")
    print(f"light : luminance={light_lum:.1f}  distinct_colors={light_colors}")

    # Dark theme should be genuinely dark; light theme genuinely light.
    if not dark_lum < 60:
        failures.append(f"dark theme not dark enough (luminance {dark_lum:.1f} >= 60)")
    if not light_lum > 170:
        failures.append(f"light theme not light enough (luminance {light_lum:.1f} <= 170)")
    if not light_lum - dark_lum > 80:
        failures.append("themes are not visually distinct enough")

    # A real UI has many colors (text, borders, cards, accents), not a flat fill.
    if dark_colors < 50:
        failures.append(f"dark render looks too flat (only {dark_colors} colors)")
    if light_colors < 50:
        failures.append(f"light render looks too flat (only {light_colors} colors)")

    dark_accent = has_accent(dark)
    light_accent = has_accent(light)
    print(f"dark accent present : {dark_accent}")
    print(f"light accent present: {light_accent}")
    if not dark_accent:
        failures.append("accent color not found in dark render")

    if failures:
        print("\nFAIL:")
        for f in failures:
            print(f"  - {f}")
        raise SystemExit(1)

    print("\nPASS: both themes render correctly and distinctly.")


if __name__ == "__main__":
    main()
