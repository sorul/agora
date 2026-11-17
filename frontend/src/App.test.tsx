import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'

beforeEach(() => {
  // The setup view loads the catalog; keep it pending for these checks.
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('App', () => {
  it('shows the Spanish product heading and subtitle', () => {
    render(<App />)

    expect(
      screen.getByRole('heading', { level: 1, name: 'Ágora' }),
    ).toBeDefined()
    expect(
      screen.getByText('Plataforma de debates políticos multiagente'),
    ).toBeDefined()
  })

  it('always shows the simulation notice', () => {
    render(<App />)

    expect(screen.getByRole('note').textContent).toBe(
      'Modo simulación: partidos y portavoces ficticios. Las intervenciones ' +
        'no han sido verificadas con documentos.',
    )
  })
})
