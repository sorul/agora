import { describe, expect, it } from 'vitest'
import { models } from '../test/fixtures.ts'
import {
  initialModelId,
  isWithinWords,
  modelLabel,
  modelPriceText,
  wordsForModel,
  wordsRangeMessage,
} from './models.ts'

const [simulated, flash] = models

describe('initialModelId', () => {
  it('prefers the server default when it is listed', () => {
    expect(initialModelId(models, 'gemini/gemini-flash-latest')).toBe(
      'gemini/gemini-flash-latest',
    )
  })

  it('falls back to the flagged default, then the first profile', () => {
    expect(initialModelId(models, 'unknown')).toBe('fake/debate')
    expect(initialModelId([flash], undefined)).toBe(flash.id)
  })
})

describe('isWithinWords', () => {
  it('accepts integers inside the profile range only', () => {
    expect(isWithinWords('60', flash)).toBe(true)
    expect(isWithinWords('400', flash)).toBe(true)
    expect(isWithinWords('59', flash)).toBe(false)
    expect(isWithinWords('401', flash)).toBe(false)
    expect(isWithinWords('100.5', flash)).toBe(false)
    expect(isWithinWords('', flash)).toBe(false)
  })
})

describe('wordsForModel', () => {
  it('keeps an in-range value and resets the rest to the default', () => {
    expect(wordsForModel('250', flash)).toBe('250')
    expect(wordsForModel('1200', flash)).toBe('200')
    expect(wordsForModel('abc', simulated)).toBe('300')
  })
})

describe('wordsRangeMessage', () => {
  it('mirrors the server message', () => {
    expect(wordsRangeMessage(flash)).toBe(
      'Con Gemini Flash (recomendado), las palabras por intervención ' +
        'deben estar entre 60 y 400.',
    )
  })
})

describe('modelPriceText', () => {
  it('formats both prices per 1000 tokens in euros', () => {
    expect(modelPriceText(flash)).toBe(
      'Precio por 1000 tokens: entrada 0,00028 €, salida 0,0023 €.',
    )
  })

  it('says when the price is unknown', () => {
    expect(modelPriceText(simulated)).toBe(
      'Precio por 1000 tokens: precio no disponible.',
    )
    expect(
      modelPriceText({ ...flash, price_out_eur_per_1k: null }),
    ).toBe(
      'Precio por 1000 tokens: entrada 0,00028 €, salida precio no ' +
        'disponible.',
    )
  })
})

describe('modelLabel', () => {
  it('uses the catalog label and falls back to the id', () => {
    expect(modelLabel(models, 'fake/debate')).toBe('Simulado (sin coste)')
    expect(modelLabel(models, 'gemini/old')).toBe('gemini/old')
  })
})
