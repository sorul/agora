// Conversions between stored settings (`/api/settings`) and the values
// their inputs edit.

import type { SettingEntry, SettingValue } from '../api/types.ts'

// Value being edited: text for inputs and selects, a flag for checkboxes.
export type DraftValue = string | boolean

// Spanish names of the registry sections; unknown ones show verbatim.
export const SECTION_LABELS: Record<string, string> = {
  models: 'Modelos',
  coordinator: 'Coordinación',
  memory: 'Memoria',
  repetition: 'Detección de repeticiones',
  parallel: 'Ejecución en paralelo',
  retrieval: 'Recuperación de documentos',
  search: 'Búsqueda web',
  logging: 'Registro',
  debate: 'Debate',
}

// The text an input shows for a stored value.
export function draftOf(entry: SettingEntry): DraftValue {
  if (entry.type === 'boolean') return entry.value === true
  return entry.value === null ? '' : String(entry.value)
}

// The draft converted to what the server expects for its type.
export function valueOf(entry: SettingEntry, draft: DraftValue): SettingValue {
  if (typeof draft === 'boolean') return draft
  const text = draft.trim()
  if (text === '' && entry.nullable) return null
  switch (entry.type) {
    case 'integer':
    case 'number': {
      const number = Number(text.replace(',', '.'))
      // An unparsable value goes as typed: the server explains it.
      return text !== '' && Number.isFinite(number) ? number : text
    }
    case 'decimal':
      return text.replace(',', '.')
    default:
      return text
  }
}
