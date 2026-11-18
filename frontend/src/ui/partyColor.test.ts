import { describe, expect, it } from 'vitest'
import { realParties } from '../test/fixtures.ts'
import {
  NEUTRAL_PARTY_COLOR,
  contrastRatio,
  partyColor,
  partyColorVars,
  readableTextColor,
  relativeLuminance,
} from './partyColor.ts'

describe('relativeLuminance', () => {
  it('follows the WCAG definition at both ends', () => {
    expect(relativeLuminance('#000000')).toBe(0)
    expect(relativeLuminance('#FFFFFF')).toBe(1)
  })

  it('rejects anything that is not #RRGGBB', () => {
    expect(relativeLuminance('red')).toBeNull()
    expect(relativeLuminance('#FFF')).toBeNull()
    expect(relativeLuminance('#GG0000')).toBeNull()
  })
})

describe('contrastRatio', () => {
  it('is 21:1 between black and white', () => {
    expect(contrastRatio('#000000', '#FFFFFF')).toBeCloseTo(21, 5)
  })
})

describe('partyColor', () => {
  it('normalises valid colors to uppercase', () => {
    expect(partyColor('#e30613')).toBe('#E30613')
  })

  it.each([undefined, null, '', 'blue', '#12345', '#1234567'])(
    'falls back to the neutral color for %s',
    (value) => {
      expect(partyColor(value)).toBe(NEUTRAL_PARTY_COLOR)
    },
  )
})

describe('readableTextColor', () => {
  const catalog = [
    ...realParties.map((p) => [p.acronym, p.color] as const),
    ['neutral', NEUTRAL_PARTY_COLOR] as const,
  ]

  it.each(catalog)(
    '%s text reaches at least 4.5:1 on its color',
    (_handle, color) => {
      const text = readableTextColor(color)
      expect(['#000000', '#FFFFFF']).toContain(text)
      expect(contrastRatio(color, text)).toBeGreaterThanOrEqual(4.5)
    },
  )

  it('picks the text color with the higher contrast', () => {
    expect(readableTextColor('#F4C430')).toBe('#000000')
    expect(readableTextColor('#0056A6')).toBe('#FFFFFF')
  })

  it('treats an invalid color as the neutral fallback', () => {
    expect(readableTextColor('nope')).toBe(
      readableTextColor(NEUTRAL_PARTY_COLOR),
    )
  })
})

describe('partyColorVars', () => {
  it('exposes the color and its text color as CSS custom properties', () => {
    expect(partyColorVars('#0056a6')).toEqual({
      '--party-color': '#0056A6',
      '--party-text': '#FFFFFF',
    })
  })
})
