// Minimal inline-SVG icon set - avoids an icon-font or package dependency.
// Each icon is a 24x24 stroke drawn with currentColor so it inherits color/size.

import type { SVGProps } from 'react'

type IconProps = SVGProps<SVGSVGElement> & { size?: number }

function Svg({ size = 18, children, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  )
}

// Brand mark: a monogram "P" standing in open water - a nineshift is a carry
// between waterways. Drawn for the 30px topbar tile, so it uses a heavier
// stroke and fewer shapes than the utility icon set.
export function IconBrand({ size = 23, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.3}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      <path d="M7.4 17.4V3.6h4.2a4 4 0 0 1 0 8H7.4" />
      <path
        d="M3.2 20.6c1.2-1 2.4-1 3.6 0s2.4 1 3.6 0 2.4-1 3.6 0 2.4 1 3.6 0"
        opacity="0.8"
      />
    </svg>
  )
}

export function IconPlay(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M6 4.5 19 12 6 19.5z" fill="currentColor" stroke="none" />
    </Svg>
  )
}

export function IconSearch(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="11" cy="11" r="7" />
      <path d="m20 20-3.5-3.5" />
    </Svg>
  )
}

export function IconSun(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="12" cy="12" r="4.2" />
      <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
    </Svg>
  )
}

export function IconMoon(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z" />
    </Svg>
  )
}

export function IconPalette(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 3a9 9 0 1 0 0 18h1.5a2 2 0 0 0 1.6-3.2 2 2 0 0 1 1.6-3.2H18a3 3 0 0 0 3-3A9 9 0 0 0 12 3z" />
      <circle cx="7.5" cy="12" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="10" cy="8" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="14.5" cy="7.5" r="1.1" fill="currentColor" stroke="none" />
    </Svg>
  )
}

export function IconCheck(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m5 12.5 4.5 4.5L19 7" />
    </Svg>
  )
}

export function IconPlus(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 5v14M5 12h14" />
    </Svg>
  )
}

export function IconList(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M8 6h13M8 12h13M8 18h13" />
      <path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01" />
    </Svg>
  )
}

export function IconFolder(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
    </Svg>
  )
}

export function IconFile(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M13 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9z" />
      <path d="M13 3v6h6" />
    </Svg>
  )
}

export function IconChevronLeft(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m15 6-6 6 6 6" />
    </Svg>
  )
}

export function IconChevronDown(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m6 9 6 6 6-6" />
    </Svg>
  )
}

export function IconChevronRight(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m9 6 6 6-6 6" />
    </Svg>
  )
}

export function IconChevronUp(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m6 15 6-6 6 6" />
    </Svg>
  )
}

export function IconClose(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M6 6l12 12M18 6 6 18" />
    </Svg>
  )
}

/** Pop a panel out of the dock into a floating window. */
export function IconPopOut(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M14 4h6v6M20 4l-8 8" />
      <path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
    </Svg>
  )
}

/** Return a floating panel to the docked grid. */
export function IconDock(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M9 3v18M3 9h6M3 15h6" />
      <rect x="3" y="3" width="18" height="18" rx="2" />
    </Svg>
  )
}

/** Sliders - node settings / inspector. */
export function IconSliders(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
      <circle cx="16" cy="7" r="2" />
      <circle cx="10" cy="17" r="2" />
    </Svg>
  )
}

/** Terminal window - run log / results. */
export function IconTerminal(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="m7 9 3 3-3 3M13 15h4" />
    </Svg>
  )
}

/** Two panes - the panels menu. */
export function IconPanel(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M14 4v16M3 12h11" />
    </Svg>
  )
}

export function IconWarning(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 3 2.5 20h19z" />
      <path d="M12 9v5M12 17.2v.1" />
    </Svg>
  )
}

export function IconClock(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 1.8" />
    </Svg>
  )
}

export function IconRefresh(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M20 11a8 8 0 1 0-2.3 6.3" />
      <path d="M20 4v7h-7" />
    </Svg>
  )
}

export function IconCube(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 3 3 8l9 5 9-5-9-5z" />
      <path d="M3 8v8l9 5 9-5V8" />
      <path d="M12 13v8" />
    </Svg>
  )
}

export function IconLayers(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="m12 3 9 5-9 5-9-5 9-5z" />
      <path d="m3 13 9 5 9-5" />
    </Svg>
  )
}

/* ---- Node / file-type glyphs ------------------------------------------- */

/** Table / spreadsheet - for readers like read.csv. */
export function IconTable(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M3 9.5h18M3 15h18M9.5 4v16M15 4v16" />
    </Svg>
  )
}

/** Funnel - for row.filter. */
export function IconFunnel(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M3 4.5h18l-7 8v6l-4 2v-8z" />
    </Svg>
  )
}

/** Braces with a plus - for field.create (new derived field). */
export function IconFieldPlus(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M8 4c-1.7 0-2.5.8-2.5 2.5V9c0 1.2-.8 2-2 2.5v1C4.7 13 5.5 13.8 5.5 15v2.5C5.5 19.2 6.3 20 8 20" />
      <path d="M16 4c1.7 0 2.5.8 2.5 2.5" />
      <path d="M13 11h7M16.5 7.5v7" />
    </Svg>
  )
}

/** Database cylinder - for writers like write.geopackage. */
export function IconDatabase(props: IconProps) {
  return (
    <Svg {...props}>
      <ellipse cx="12" cy="5.5" rx="8" ry="3" />
      <path d="M4 5.5v13c0 1.66 3.58 3 8 3s8-1.34 8-3v-13" />
      <path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3" />
    </Svg>
  )
}

/** Map / pin - generic geospatial operations. */
export function IconMap(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 21s7-6.3 7-11.5A7 7 0 0 0 5 9.5C5 14.7 12 21 12 21z" />
      <circle cx="12" cy="9.5" r="2.4" />
    </Svg>
  )
}

/** Fallback for node types without a specific glyph. */
export function IconNode(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
      <path d="M10 6.5h4a3 3 0 0 1 3 3V14" />
    </Svg>
  )
}

/** Tidy the graph into columns: three cards in a row with flow arrows. */
export function IconArrange(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="2.5" y="9" width="5" height="6" rx="1.2" />
      <rect x="16.5" y="9" width="5" height="6" rx="1.2" />
      <path d="M7.5 12h9" />
      <path d="m13.5 9.5 2.5 2.5-2.5 2.5" />
    </Svg>
  )
}

/* ---- Attribute-transform glyphs ---------------------------------------- */

/** Columns, middle one highlighted - for field.select (keep/choose columns). */
export function IconColumns(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="9" y="4" width="6" height="16" rx="1" fill="currentColor" stroke="none" opacity="0.2" />
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M9 4v16M15 4v16" />
    </Svg>
  )
}

/** A label / tag - for field.rename. */
export function IconTag(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M3 5h11l6 7-6 7H3z" />
      <circle cx="7" cy="12" r="1.2" />
    </Svg>
  )
}

/** Crossing arrows - for field.cast (change a value's type). */
export function IconConvert(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M4 7h3l10 10h3" />
      <path d="M4 17h3l10-10h3" />
      <path d="m17.5 4.5 2.5 2.5-2.5 2.5" />
      <path d="m17.5 14.5 2.5 2.5-2.5 2.5" />
    </Svg>
  )
}

/** Down arrow beside ranked lines - for row.sort. */
export function IconSort(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M7 4v15M7 19l-3-3M7 19l3-3" />
      <path d="M13 6h7M13 11h5M13 16h3" />
    </Svg>
  )
}

/** Two overlapping squares - for row.dedupe (remove duplicate rows). */
export function IconUnique(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="3" width="12" height="12" rx="2" />
      <rect x="9" y="9" width="12" height="12" rx="2" />
    </Svg>
  )
}

/** Two opposing horizontal arrows - for field.replace (swap text in place). */
export function IconReplace(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M4 8h13" />
      <path d="m14 5 3 3-3 3" />
      <path d="M20 16H7" />
      <path d="m10 13-3 3 3 3" />
    </Svg>
  )
}

/* ---- Geometry-transform glyphs ----------------------------------------- */

/** Globe with meridians - for geometry.reproject. */
export function IconGlobe(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="12" cy="12" r="9" />
      <path d="M3 12h18" />
      <path d="M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18" />
    </Svg>
  )
}

/** A point with a dashed ring around it - for geometry.buffer. */
export function IconBuffer(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="12" cy="12" r="2.6" fill="currentColor" stroke="none" />
      <circle cx="12" cy="12" r="8" strokeDasharray="2.4 2.6" />
    </Svg>
  )
}

/** Crosshair target - for geometry.centroid. */
export function IconTarget(props: IconProps) {
  return (
    <Svg {...props}>
      <circle cx="12" cy="12" r="7" />
      <circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3" />
    </Svg>
  )
}

/** A jagged line reducing to a straight one - for geometry.simplify. */
export function IconSimplify(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M3 17l3.5-7 2.5 4 3-7" opacity="0.55" />
      <path d="M14 8h7" />
      <path d="m18 5 3 3-3 3" opacity="0" />
    </Svg>
  )
}

/** A shield with a check - for geometry.make_valid. */
export function IconShieldCheck(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 3 5 6v5c0 4.6 3 8 7 10 4-2 7-5.4 7-10V6z" />
      <path d="m9 12 2 2 4-4" />
    </Svg>
  )
}

/** Swap X (across) and Y (down) - for geometry.flip_coordinates. */
export function IconSwap(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M4 8h13" />
      <path d="m14 5 3 3-3 3" />
      <path d="M8 4v13" />
      <path d="m5 14 3 3 3-3" />
    </Svg>
  )
}

/** A dashed enclosing rectangle - for geometry.bounding_box. */
export function IconBounds(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="4" y="4" width="16" height="16" rx="1.5" strokeDasharray="3 2.6" />
      <path d="M4 4h3M4 4v3M20 4h-3M20 4v3M4 20h3M4 20v-3M20 20h-3M20 20v-3" />
    </Svg>
  )
}

/** A ruler with tick marks - for geometry.measure. */
export function IconRuler(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="2.5" y="8" width="19" height="8" rx="1.5" />
      <path d="M7 8v4M11 8v3M15 8v4M19 8v3" />
    </Svg>
  )
}

/** Brackets around a point - for geometry.from_wkt (text → geometry). */
export function IconWkt(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M6 4H4v16h2M18 4h2v16h-2" />
      <circle cx="12" cy="12" r="2.4" fill="currentColor" stroke="none" />
    </Svg>
  )
}

/* ---- Validation-gate glyphs -------------------------------------------- */

/** A list with a check - for validate.required (fields that must be filled). */
export function IconListCheck(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M9 6h11M9 12h11M9 18h7" />
      <path d="m3.5 5.5 1.6 1.6 2.6-3" />
    </Svg>
  )
}

/** A box with a check - for validate.domain (value must be in an allowed set). */
export function IconDomain(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="4" y="4" width="16" height="16" rx="3" />
      <path d="m8 12 3 3 5-6" />
    </Svg>
  )
}

/** A hexagon with a check - for validate.geometry_valid. */
export function IconValidGeom(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 3 20 7.5v9L12 21 4 16.5v-9z" />
      <path d="m8.5 12 2.5 2.5 4.5-5" />
    </Svg>
  )
}

/** Overlapping squares with a check - for validate.unique (no duplicates). */
export function IconUniqueCheck(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="3" width="11" height="11" rx="2" />
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="m11.5 14.5 1.8 1.8 3.2-3.6" />
    </Svg>
  )
}

/* ---- Join glyphs -------------------------------------------------------- */

/** Two overlapping layers joined by a link - for join.spatial (overlay by area). */
export function IconSpatialJoin(props: IconProps) {
  return (
    <Svg {...props}>
      <path d="M12 3 21 7.5 12 12 3 7.5z" />
      <path d="m3 12 9 4.5L21 12" opacity="0.65" />
      <path d="m3 16.5 9 4.5 9-4.5" opacity="0.4" />
    </Svg>
  )
}

/** Two nodes linked by a key line - for join.field (match by equal value). */
export function IconFieldJoin(props: IconProps) {
  return (
    <Svg {...props}>
      <rect x="3" y="5" width="7" height="6" rx="1.5" />
      <rect x="14" y="13" width="7" height="6" rx="1.5" />
      <path d="M10 8h3a2 2 0 0 1 2 2v3" />
      <path d="M13 12.5h4" />
    </Svg>
  )
}