// Pure helpers for the per-debate model choice and its word range.

import { formatEur } from '../api/format.ts'
import type { ModelProfile } from '../api/types.ts'

// The server default when listed, else the flagged default, else the
// first profile. `models` must not be empty.
export function initialModelId(
  models: ModelProfile[],
  serverDefault: string | null | undefined,
): string {
  const listed = models.find((model) => model.id === serverDefault)
  return (listed ?? models.find((model) => model.default) ?? models[0]).id
}

// Whole number of words inside the profile's range.
export function isWithinWords(value: string, profile: ModelProfile): boolean {
  const n = value.trim() === '' ? NaN : Number(value)
  return (
    Number.isInteger(n) && n >= profile.min_words && n <= profile.max_words
  )
}

// After a model change: keep a value that still fits, else the default.
export function wordsForModel(current: string, profile: ModelProfile): string {
  return isWithinWords(current, profile)
    ? current
    : String(profile.default_words)
}

// Mirrors the create route's 422 message.
export function wordsRangeMessage(profile: ModelProfile): string {
  return (
    `Con ${profile.label}, las palabras por intervención deben estar ` +
    `entre ${profile.min_words} y ${profile.max_words}.`
  )
}

const UNKNOWN_PRICE = 'precio no disponible'

function price(amount: string | null): string {
  return amount === null ? UNKNOWN_PRICE : formatEur(amount)
}

export function modelPriceText(profile: ModelProfile): string {
  const { price_in_eur_per_1k: input, price_out_eur_per_1k: output } =
    profile
  const prices =
    input === null && output === null
      ? UNKNOWN_PRICE
      : `entrada ${price(input)}, salida ${price(output)}`
  return `Precio por 1000 tokens: ${prices}.`
}

// Label of a catalog model, or its id when it is not listed (e.g. a
// historical debate whose model left the catalog).
export function modelLabel(models: ModelProfile[], id: string): string {
  return models.find((model) => model.id === id)?.label ?? id
}
