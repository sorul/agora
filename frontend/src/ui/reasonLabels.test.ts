/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { codeLabel, hasCodeLabel } from './reasonLabels.ts'

// The backend catalogue, outside the Vite root, read from disk (tests
// run from `frontend/`).
const catalogue = readFileSync(
  resolve(process.cwd(), '../odd/tasks/phase-6-reason-codes.md'),
  'utf8',
)

// Every backticked code of the first column; `llm_failed:<detail>`
// templates keep their prefix only.
function catalogueCodes(markdown: string): string[] {
  const codes: string[] = []
  for (const line of markdown.split('\n')) {
    if (!line.startsWith('| `')) continue
    const first = line.split('|')[1]
    for (const match of first.matchAll(/`([^`]+)`/g)) {
      codes.push(match[1].replace(/:<[^>]+>$/, ''))
    }
  }
  return codes
}

describe('reason-code labels', () => {
  it('reads the catalogue', () => {
    expect(catalogueCodes(catalogue).length).toBeGreaterThan(100)
  })

  it('has a Spanish label for every catalogued code', () => {
    const missing = catalogueCodes(catalogue).filter(
      (code) => !hasCodeLabel(code),
    )
    expect(missing).toEqual([])
  })

  it('labels a known code in Spanish', () => {
    expect(codeLabel('budget_exhausted')).toBe('Presupuesto agotado')
  })

  it('labels a prefix:detail code from both parts', () => {
    expect(codeLabel('llm_failed:timeout')).toBe(
      'Fallo del modelo de lenguaje: tiempo agotado',
    )
    expect(codeLabel('llm_skipped:call_cap')).toBe(
      'Modelo de lenguaje omitido: límite de llamadas alcanzado',
    )
    expect(codeLabel('server_crash:checkpoint_mismatch')).toBe(
      'Cierre inesperado del servidor: el estado guardado no coincide',
    )
  })

  it('falls back to the raw code when unknown', () => {
    expect(codeLabel('brand_new_code')).toBe('brand_new_code')
    expect(codeLabel('llm_failed:brand_new')).toBe(
      'Fallo del modelo de lenguaje: brand_new',
    )
    expect(codeLabel('')).toBe('')
  })
})
