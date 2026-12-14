/** Header icons for the Help and About buttons.
 *
 * Kept out of Icons.tsx (the brand/app icon set) so the two sets can evolve
 * independently; same 18px stroke style as the rest of the header. */

interface AppIconProps {
  size?: number
}

/** Question mark in a circle - opens the user guide. */
export function HelpIcon({ size = 18 }: AppIconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9a2.6 2.6 0 1 1 3.6 2.4c-.7.3-1.1.9-1.1 1.8" />
      <path d="M12 17h.01" />
    </svg>
  )
}

/** Lowercase i in a circle - opens About. */
export function InfoIcon({ size = 18 }: AppIconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5" />
      <path d="M12 8h.01" />
    </svg>
  )
}
