// Party colors come from the API (`Party.color`); nothing here knows a
// specific party. Text on a party color is black or white, whichever
// contrasts more (WCAG 2.x relative luminance).

import type { CSSProperties } from 'react'

// Same neutral gray the backend uses for parties without a color.
export const NEUTRAL_PARTY_COLOR = '#6B7280'

const BLACK = '#000000'
const WHITE = '#FFFFFF'
const HEX = /^#[0-9A-Fa-f]{6}$/

// The color normalised to uppercase `#RRGGBB`, or the neutral fallback.
export function partyColor(value: string | null | undefined): string {
  return value && HEX.test(value) ? value.toUpperCase() : NEUTRAL_PARTY_COLOR
}

function channel(hex: string, offset: number): number {
  const srgb = parseInt(hex.slice(offset, offset + 2), 16) / 255
  return srgb <= 0.04045 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4
}

// WCAG relative luminance in [0, 1]; `null` for anything but `#RRGGBB`.
export function relativeLuminance(hex: string): number | null {
  if (!HEX.test(hex)) {
    return null
  }
  return (
    0.2126 * channel(hex, 1) +
    0.7152 * channel(hex, 3) +
    0.0722 * channel(hex, 5)
  )
}

// WCAG contrast ratio between two valid colors, from 1 to 21.
export function contrastRatio(first: string, second: string): number {
  const a = relativeLuminance(partyColor(first)) ?? 0
  const b = relativeLuminance(partyColor(second)) ?? 0
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}

// Black or white text, whichever contrasts more with the party color.
export function readableTextColor(value: string | null | undefined): string {
  const color = partyColor(value)
  return contrastRatio(color, BLACK) >= contrastRatio(color, WHITE)
    ? BLACK
    : WHITE
}

// Custom properties consumed by `.party-*` styles in `index.css`.
export function partyColorVars(
  value: string | null | undefined,
): CSSProperties & Record<'--party-color' | '--party-text', string> {
  return {
    '--party-color': partyColor(value),
    '--party-text': readableTextColor(value),
  }
}
