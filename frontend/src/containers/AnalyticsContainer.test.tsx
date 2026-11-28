import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  debateAnalytics,
  globalAnalytics,
  historyEntry,
  historyPage,
  parties,
  usage,
} from '../test/fixtures.ts'
import { AnalyticsContainer } from './AnalyticsContainer.tsx'

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

type Handler = (url: string) => Response | undefined

function stubApi(handler: Handler = () => undefined) {
  const fetchMock = vi.fn(async (url: string) => {
    const handled = handler(url)
    if (handled !== undefined) return handled
    if (url === '/api/analytics') return json(200, globalAnalytics())
    if (url === '/api/parties') return json(200, parties)
    if (url.startsWith('/api/debates?')) {
      return json(200, historyPage([historyEntry()]))
    }
    if (url === '/api/debates/debate-1/analytics') {
      return json(200, debateAnalytics())
    }
    return json(404, { detail: `unexpected ${url}` })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

// The value next to a `<dt>` of `scope`.
function value(scope: HTMLElement, term: string): string {
  const dt = within(scope).getByText(term, { selector: 'dt' })
  return dt.nextElementSibling?.textContent ?? ''
}

function rows(name: string, scope: HTMLElement = document.body): string[][] {
  const table = within(scope).getByRole('table', { name })
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent ?? ''),
    )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('AnalyticsContainer', () => {
  it('keeps the section heading', () => {
    stubApi()
    render(<AnalyticsContainer />)
    expect(screen.getByRole('heading', { name: 'Analítica' })).toBeDefined()
    expect(screen.getByText('Cargando analítica…')).toBeDefined()
  })

  it('shows the global totals, telling estimates from reported usage', async () => {
    stubApi()
    render(<AnalyticsContainer />)
    const global = await screen.findByRole('region', { name: 'Resumen global' })

    expect(value(global, 'Gasto total')).toBe('0,0300 €')
    expect(value(global, 'Modelos de lenguaje')).toBe('0,0200 €')
    expect(value(global, 'Búsqueda web')).toBe('0,0100 €')
    expect(value(global, 'Coste con uso informado por el proveedor')).toBe(
      '0,0150 €',
    )
    expect(value(global, 'Coste estimado por Ágora')).toBe('0,0050 €')
    expect(value(global, 'Peticiones al modelo')).toBe('4')
    expect(value(global, 'Debates completados')).toBe('2 de 3')
    expect(value(global, 'Coste medio por debate completado')).toBe('0,0100 €')
    expect(value(global, 'Duración media')).toBe('12 min 5 s')

    expect(rows('Tokens', global)).toEqual([
      ['Informados por el proveedor', '3000', '600'],
      ['Estimados por Ágora (1 llamadas sin uso informado)', '900', '200'],
    ])
    expect(rows('Coste por función', global).map((row) => row[0])).toEqual([
      'Intervenciones de los portavoces',
      'Verificación',
    ])
    expect(rows('Coste por proveedor y modelo')[0].slice(0, 2)).toEqual([
      'gemini',
      'gemini/gemini-flash-latest',
    ])
    const missing = within(global).getByRole('list', { name: 'No disponible' })
    expect(missing.textContent).toContain('Coste facturado por el proveedor')
    expect(missing.textContent).toContain(
      'Las facturas de los proveedores no se guardan',
    )
  })

  it('shows unreported usage as not available, never as zero', async () => {
    stubApi((url) =>
      url === '/api/analytics'
        ? json(
            200,
            globalAnalytics({
              usage: usage({
                reported_calls: 0,
                reported_cost_eur: null,
                reported_input_tokens: null,
                reported_output_tokens: null,
              }),
              avg_cost_per_completed_debate_eur: null,
              avg_duration_seconds: null,
            }),
          )
        : undefined,
    )
    render(<AnalyticsContainer />)
    const global = await screen.findByRole('region', { name: 'Resumen global' })

    expect(value(global, 'Coste con uso informado por el proveedor')).toBe(
      'No disponible',
    )
    expect(value(global, 'Coste medio por debate completado')).toBe(
      'No disponible',
    )
    expect(rows('Tokens', global)[0]).toEqual([
      'Informados por el proveedor',
      'No disponible',
      'No disponible',
    ])
  })

  it('shows the per-debate costs, metrics and unavailable ones', async () => {
    const fetchMock = stubApi()
    render(<AnalyticsContainer />)
    fireEvent.change(await screen.findByLabelText('Debate'), {
      target: { value: 'debate-1' },
    })
    const view = await screen.findByRole('region', {
      name: 'Analítica del debate',
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/debates/debate-1/analytics',
      undefined,
    )

    // Party order of the debate, not ranked by cost.
    expect(rows('Coste por portavoz', view).map((row) => row[0])).toEqual([
      'Partido Alfa',
      'Partido Beta',
    ])
    expect(rows('Coste por función', view).map((row) => row[0])).toEqual([
      'Intervenciones de los portavoces',
      'Coordinación',
      'Resumen de memoria',
      'Extracción de afirmaciones',
      'Verificación',
    ])
    expect(rows('Coste por ronda', view)[0][0]).toBe('Ronda 1')
    expect(value(view, 'Estado')).toBe('Detenido')
    expect(value(view, 'Búsqueda web')).toBe('0 €')
    expect(value(view, 'Llamadas fallidas o canceladas')).toBe('1')
    expect(value(view, 'Latencia media')).toBe('812 ms')
    expect(value(view, 'Aciertos de la caché de recuperación')).toBe(
      'No disponible',
    )
    expect(value(view, 'Aciertos de la caché de verificación')).toBe('50 %')
    expect(value(view, 'Selecciones deterministas / con modelo')).toBe('6 / 1')
    expect(value(view, 'Repeticiones detectadas')).toBe(
      '2 (Repetición exacta: 1, Intervención casi idéntica: 1)',
    )
    const missing = within(view).getByRole('list', { name: 'No disponible' })
    expect(missing.textContent).toContain(
      'Separación entre llamadas fallidas y canceladas',
    )
  })

  it('opens the given debate directly', async () => {
    stubApi()
    render(<AnalyticsContainer initialDebateId="debate-1" />)
    expect(
      await screen.findByRole('region', { name: 'Analítica del debate' }),
    ).toBeDefined()
    expect((screen.getByLabelText('Debate') as HTMLSelectElement).value).toBe(
      'debate-1',
    )
  })

  it('shows an empty state without debates', async () => {
    stubApi((url) =>
      url.startsWith('/api/debates?') ? json(200, historyPage([])) : undefined,
    )
    render(<AnalyticsContainer />)
    expect(
      await screen.findByText('Todavía no hay debates que analizar.'),
    ).toBeDefined()
  })

  it('shows the server error', async () => {
    stubApi((url) =>
      url === '/api/analytics'
        ? json(500, { detail: 'Fallo de base de datos.' })
        : undefined,
    )
    render(<AnalyticsContainer />)
    expect((await screen.findByRole('alert')).textContent).toBe(
      'No se pudo cargar la analítica: Fallo de base de datos.',
    )
  })
})
