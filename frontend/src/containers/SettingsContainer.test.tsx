import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SettingEntry, SettingsPayload } from '../api/types.ts'
import { SettingsContainer } from './SettingsContainer.tsx'

function entry(overrides: Partial<SettingEntry>): SettingEntry {
  return {
    key: 'retrieval_top_k',
    group: 'application',
    section: 'retrieval',
    label: 'Pasajes recuperados',
    description: 'Número de pasajes que se recuperan por consulta.',
    type: 'integer',
    nullable: false,
    value: 5,
    default: 5,
    source: 'default',
    locked_by_env: false,
    requires_restart: true,
    pending_restart: false,
    minimum: 1,
    maximum: 50,
    ...overrides,
  }
}

const payload: SettingsPayload = {
  application: [
    entry({}),
    entry({
      key: 'default_model',
      section: 'models',
      label: 'Modelo por defecto de los debates',
      description: 'Modelo de los portavoces cuando un debate nuevo no elige otro.',
      type: 'model',
      value: 'fake/debate',
      default: 'fake/debate',
      source: 'env',
      locked_by_env: true,
      minimum: null,
      maximum: null,
      choices: ['fake/debate', 'gemini/gemini-flash-latest'],
    }),
    entry({
      key: 'log_level',
      section: 'logging',
      label: 'Nivel de registro',
      description: 'Gravedad mínima de los mensajes que se registran.',
      type: 'choice',
      value: 'DEBUG',
      default: 'INFO',
      source: 'override',
      pending_restart: true,
      minimum: null,
      maximum: null,
      choices: ['DEBUG', 'INFO', 'WARNING'],
    }),
  ],
  debate_defaults: [
    entry({
      key: 'fact_check_enabled',
      group: 'debate_defaults',
      section: 'debate',
      label: 'Verificación de hechos',
      description: 'Activa la verificación independiente de cada ronda.',
      type: 'boolean',
      value: true,
      default: true,
      requires_restart: false,
      minimum: null,
      maximum: null,
    }),
    entry({
      key: 'max_cost_eur',
      group: 'debate_defaults',
      section: 'debate',
      label: 'Presupuesto máximo',
      description: 'Gasto máximo de un debate nuevo, en euros.',
      type: 'decimal',
      value: '1',
      default: '1',
      requires_restart: false,
      minimum: null,
      maximum: null,
      exclusive_minimum: '0',
    }),
  ],
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

type Handler = (url: string, init?: RequestInit) => Response | undefined

function stubApi(handler: Handler = () => undefined) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const handled = handler(url, init)
    if (handled !== undefined) return handled
    if (url === '/api/settings') return json(200, payload)
    return json(404, { detail: `unexpected ${url}` })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function setting(label: string): HTMLElement {
  const input = screen.getByLabelText(label)
  const item = input.closest('.setting')
  if (!(item instanceof HTMLElement)) throw new Error(`no setting ${label}`)
  return item
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('SettingsContainer', () => {
  it('keeps the heading and shows a loading state', () => {
    stubApi()
    render(<SettingsContainer />)
    expect(screen.getByRole('heading', { name: 'Configuración' })).toBeDefined()
    expect(screen.getByText('Cargando configuración…')).toBeDefined()
  })

  it('separates application settings from new-debate defaults, by section', async () => {
    stubApi()
    render(<SettingsContainer />)
    const app = await screen.findByRole('region', { name: 'Aplicación' })
    const debate = screen.getByRole('region', {
      name: 'Valores por defecto de los debates nuevos',
    })

    const retrieval = within(app).getByRole('group', {
      name: 'Recuperación de documentos',
    })
    expect(within(retrieval).getByLabelText('Pasajes recuperados')).toBeDefined()
    expect(
      within(retrieval).getByText(
        'Número de pasajes que se recuperan por consulta.',
      ),
    ).toBeDefined()
    expect(within(app).getByRole('group', { name: 'Modelos' })).toBeDefined()
    expect(within(app).queryByLabelText('Verificación de hechos')).toBeNull()
    expect(
      within(debate).getByLabelText('Verificación de hechos'),
    ).toBeDefined()
    expect(within(setting('Pasajes recuperados')).getByText('Por defecto'))
      .toBeDefined()
    expect(within(setting('Nivel de registro')).getByText('Personalizado'))
      .toBeDefined()
  })

  it('shows an env-locked setting read-only, with why', async () => {
    stubApi()
    render(<SettingsContainer />)
    await screen.findByRole('region', { name: 'Aplicación' })
    const item = setting('Modelo por defecto de los debates')

    expect(
      (screen.getByLabelText('Modelo por defecto de los debates') as HTMLSelectElement)
        .disabled,
    ).toBe(true)
    expect(within(item).getByText('Fijado en .env')).toBeDefined()
    expect(item.textContent).toContain('cámbialo allí')
    expect(within(item).queryByRole('button')).toBeNull()
  })

  it('marks restart-only settings and those pending a restart', async () => {
    stubApi()
    render(<SettingsContainer />)
    await screen.findByRole('region', { name: 'Aplicación' })

    expect(within(setting('Nivel de registro')).getByText('Pendiente de reinicio'))
      .toBeDefined()
    expect(within(setting('Pasajes recuperados')).getByText('Requiere reiniciar'))
      .toBeDefined()
    expect(
      within(setting('Pasajes recuperados')).queryByText('Pendiente de reinicio'),
    ).toBeNull()
    expect(
      within(setting('Verificación de hechos')).queryByText('Requiere reiniciar'),
    ).toBeNull()
  })

  it('saves only the changed values and shows the stored ones', async () => {
    const saved: SettingsPayload = {
      ...payload,
      application: payload.application.map((e) =>
        e.key === 'retrieval_top_k'
          ? { ...e, value: 8, source: 'override', pending_restart: true }
          : e,
      ),
      debate_defaults: payload.debate_defaults.map((e) =>
        e.key === 'max_cost_eur' ? { ...e, value: '2.5', source: 'override' } : e,
      ),
    }
    const fetchMock = stubApi((url, init) =>
      url === '/api/settings' && init?.method === 'PATCH'
        ? json(200, saved)
        : undefined,
    )
    render(<SettingsContainer />)
    await screen.findByRole('region', { name: 'Aplicación' })

    fireEvent.change(screen.getByLabelText('Pasajes recuperados'), {
      target: { value: '8' },
    })
    fireEvent.change(screen.getByLabelText('Presupuesto máximo'), {
      target: { value: '2,5' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }))

    expect(await screen.findByText('Cambios guardados.')).toBeDefined()
    const patch = fetchMock.mock.calls
      .map((args) => args as unknown as [string, RequestInit | undefined])
      .find(([, init]) => init?.method === 'PATCH')
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({
      retrieval_top_k: 8,
      max_cost_eur: '2.5',
    })
    expect(within(setting('Pasajes recuperados')).getByText('Personalizado'))
      .toBeDefined()
    expect(
      within(setting('Pasajes recuperados')).getByText('Pendiente de reinicio'),
    ).toBeDefined()
  })

  it('shows each refused value next to its field', async () => {
    stubApi((url, init) =>
      url === '/api/settings' && init?.method === 'PATCH'
        ? json(422, {
            detail: [
              {
                loc: ['body', 'retrieval_top_k'],
                msg: 'Value error, Debe estar entre 1 y 50.',
                type: 'value_error',
              },
            ],
          })
        : undefined,
    )
    render(<SettingsContainer />)
    await screen.findByRole('region', { name: 'Aplicación' })

    fireEvent.change(screen.getByLabelText('Pasajes recuperados'), {
      target: { value: '80' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }))

    const item = setting('Pasajes recuperados')
    await waitFor(() =>
      expect(item.querySelector('.field-error')?.textContent).toBe(
        'Debe estar entre 1 y 50.',
      ),
    )
    expect(screen.queryByText('Cambios guardados.')).toBeNull()
    // The edited value stays for correction.
    expect((screen.getByLabelText('Pasajes recuperados') as HTMLInputElement).value)
      .toBe('80')
  })

  it('resets an override to its default', async () => {
    const reset: SettingsPayload = {
      ...payload,
      application: payload.application.map((e) =>
        e.key === 'log_level'
          ? { ...e, value: 'INFO', source: 'default', pending_restart: false }
          : e,
      ),
    }
    const fetchMock = stubApi((_url, init) =>
      init?.method === 'DELETE' ? json(200, reset) : undefined,
    )
    render(<SettingsContainer />)
    await screen.findByRole('region', { name: 'Aplicación' })
    expect(
      within(setting('Pasajes recuperados')).queryByRole('button', {
        name: 'Restablecer valor por defecto',
      }),
    ).toBeNull()

    fireEvent.click(
      within(setting('Nivel de registro')).getByRole('button', {
        name: 'Restablecer valor por defecto',
      }),
    )

    await waitFor(() =>
      expect(within(setting('Nivel de registro')).getByText('Por defecto'))
        .toBeDefined(),
    )
    expect(fetchMock).toHaveBeenCalledWith('/api/settings/log_level', {
      method: 'DELETE',
    })
    expect((screen.getByLabelText('Nivel de registro') as HTMLSelectElement).value)
      .toBe('INFO')
  })

  it('shows the server error', async () => {
    stubApi((url) =>
      url === '/api/settings' ? json(500, { detail: 'Fallo.' }) : undefined,
    )
    render(<SettingsContainer />)
    expect((await screen.findByRole('alert')).textContent).toBe(
      'No se pudo cargar la configuración: Fallo.',
    )
  })
})
