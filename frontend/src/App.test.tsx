import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import { debateDefaults, models, parties } from './test/fixtures.ts'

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

  it('shows the simulation notice on the setup screen', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        Response.json(
          url === '/api/parties'
            ? parties
            : url === '/api/models'
              ? models
              : { ...debateDefaults, grounding_mode: 'simulation' },
        ),
      ),
    )
    render(<App />)

    expect((await screen.findByRole('note')).textContent).toBe(
      'Modo simulación: portavoces simulados. Las posturas son argumentos ' +
        'hipotéticos, no posiciones oficiales de los partidos, y no han ' +
        'sido verificadas con documentos.',
    )
  })

  it('toggles the local documents panel', () => {
    render(<App />)

    expect(screen.queryByText('Cargando documentos…')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Documentos' }))

    expect(screen.getByText('Cargando documentos…')).toBeDefined()

    fireEvent.click(screen.getByRole('button', { name: 'Ocultar documentos' }))

    expect(screen.queryByText('Cargando documentos…')).toBeNull()
  })
})
