import { describe, expect, it } from 'vitest'
import { verificationErrorLabel } from './labels.ts'

describe('verificationErrorLabel', () => {
  it('explains a verifier reply cut for lack of room', () => {
    expect(verificationErrorLabel('truncated_output: claim_extraction')).toBe(
      'La respuesta del verificador se cortó por falta de espacio; ' +
        'reintenta la verificación.',
    )
  })

  it('keeps the invalid output message for malformed replies', () => {
    expect(verificationErrorLabel('invalid_output: fact_check')).toBe(
      'El verificador devolvió una respuesta no válida.',
    )
  })

  it('shows unknown codes verbatim and nothing without an error', () => {
    expect(verificationErrorLabel('weird: x')).toBe('Motivo: weird: x')
    expect(verificationErrorLabel(null)).toBeNull()
  })
})
