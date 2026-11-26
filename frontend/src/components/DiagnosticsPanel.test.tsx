import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DebateDiagnostics } from '../api/types.ts'
import { DiagnosticsContainer } from '../containers/DiagnosticsContainer.tsx'
import { DEBATE_ID, parties } from '../test/fixtures.ts'
import { DiagnosticsPanel } from './DiagnosticsPanel.tsx'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const data: DebateDiagnostics = {
  debate_id: DEBATE_ID,
  usage: [
    {
      agent_id: 'p-alfa',
      purpose: 'intervention',
      system_agent: false,
      calls: 2,
      incomplete_calls: 0,
      prompt_tokens: 1200,
      completion_tokens: 300,
      cost_eur: '0.0020',
      avg_latency_ms: 212.4,
    },
    {
      agent_id: 'coordinator',
      purpose: 'coordination',
      system_agent: true,
      calls: 1,
      incomplete_calls: 0,
      prompt_tokens: 90,
      completion_tokens: 10,
      cost_eur: '0.0001',
      avg_latency_ms: null,
    },
  ],
  by_purpose: [
    {
      purpose: 'coordination',
      calls: 1,
      prompt_tokens: 90,
      completion_tokens: 10,
      cost_eur: '0.0001',
    },
    {
      purpose: 'intervention',
      calls: 2,
      prompt_tokens: 1200,
      completion_tokens: 300,
      cost_eur: '0.0020',
    },
  ],
  total: {
    purpose: 'total',
    calls: 3,
    prompt_tokens: 1290,
    completion_tokens: 310,
    cost_eur: '0.0021',
  },
  caches: {
    retrieval_searches: 4,
    retrieval_cache_hits: 1,
    verification_attempts: 1,
    verification_cache_hits: 2,
    extraction_cache_hits: 0,
  },
  decisions: [
    {
      id: 7,
      ts: '2026-11-20T10:00:00Z',
      round_number: 1,
      sequence: 3,
      selected: 'p-beta',
      reason: 'balance_llm',
      rule: 'balance',
      eligible: ['p-alfa', 'p-beta'],
      deferred: [],
      ambiguity_signals: ['answered_challenge'],
      llm_called: true,
      llm_used: true,
      fallback_reason: null,
      note: 'Responde al reto.',
    },
    {
      id: 8,
      ts: '2026-11-20T10:01:00Z',
      round_number: 1,
      sequence: 4,
      selected: 'p-alfa',
      reason: 'balance',
      rule: 'balance',
      eligible: ['p-alfa'],
      deferred: [],
      ambiguity_signals: [],
      llm_called: true,
      llm_used: false,
      fallback_reason: 'llm_failed:timeout',
      note: null,
    },
  ],
  warnings: [
    {
      id: 9,
      ts: '2026-11-20T10:02:00Z',
      kind: 'repetition',
      round_number: 2,
      intervention_id: 'i-4',
      agent_id: 'p-alfa',
      reason: 'exact repeat of its intervention #1',
      detail: 'exact',
    },
  ],
  limit: 50,
}

function rows(name: string) {
  const table = screen.getByRole('table', { name })
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    )
}

describe('DiagnosticsPanel', () => {
  it('shows a loading state and an error state', () => {
    const onRefresh = vi.fn()
    const { rerender } = render(
      <DiagnosticsPanel
        load={{ status: 'loading' }}
        participants={parties}
        onRefresh={onRefresh}
      />,
    )
    expect(screen.getByRole('status').textContent).toBe(
      'Cargando diagnóstico…',
    )
    rerender(
      <DiagnosticsPanel
        load={{ status: 'error', message: 'Debate no encontrado.' }}
        participants={parties}
        onRefresh={onRefresh}
      />,
    )
    expect(screen.getByRole('alert').textContent).toBe(
      'No se pudo cargar el diagnóstico: Debate no encontrado.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Actualizar' }))
    expect(onRefresh).toHaveBeenCalledOnce()
  })

  it('renders usage, totals, caches, decisions and warnings', () => {
    render(
      <DiagnosticsPanel
        load={{ status: 'loaded', data }}
        participants={parties}
        onRefresh={() => {}}
      />,
    )
    expect(rows('Uso por agente')).toEqual([
      ['@PAL', 'Intervención', '2', '1200', '300', '0,0020 €', '212 ms'],
      [
        'Coordinador (sistema)',
        'Coordinación',
        '1',
        '90',
        '10',
        '0,0001 €',
        '—',
      ],
    ])
    expect(rows('Totales por función').at(-1)).toEqual([
      'Total',
      '3',
      '1290',
      '310',
      '0,0021 €',
    ])
    expect(screen.getByRole('list', { name: 'Cachés' }).textContent).toContain(
      'Recuperación: 1 aciertos de 4 búsquedas',
    )
    expect(rows('Decisiones del coordinador')).toEqual([
      [
        '1',
        '3',
        '@PBE',
        'Desempate del coordinador',
        '@PAL, @PBE',
        'Usado',
        'Responde al reto.',
      ],
      [
        '1',
        '4',
        '@PAL',
        'Equilibrio de turnos',
        '@PAL',
        'Regla mantenida (Fallo del modelo de lenguaje: tiempo agotado)',
        '',
      ],
    ])
    expect(rows('Avisos')).toEqual([
      [
        '2',
        'Repetición (Repetición exacta)',
        '@PAL',
        'exact repeat of its intervention #1',
      ],
    ])
  })
})

describe('DiagnosticsContainer', () => {
  it('is collapsed until opened, then fetches and refreshes', async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify(data), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    )
    vi.stubGlobal('fetch', fetchMock)
    render(
      <DiagnosticsContainer debateId={DEBATE_ID} participants={parties} />,
    )
    expect(fetchMock).not.toHaveBeenCalled()
    expect(screen.queryByRole('table')).toBeNull()

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Diagnóstico' }))
    })
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/debates/${DEBATE_ID}/diagnostics`,
      undefined,
    )
    expect(screen.getByRole('table', { name: 'Avisos' })).toBeTruthy()

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Actualizar' }))
    })
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('downloads the diagnostic export with the server filename', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url.endsWith('/diagnostics/export')
        ? new Response('{"schema_version": 1}', {
            status: 200,
            headers: {
              'Content-Type': 'application/json',
              'Content-Disposition':
                'attachment; filename="movilidad-diagnostics.json"',
            },
          })
        : new Response(JSON.stringify(data), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
    )
    vi.stubGlobal('fetch', fetchMock)
    vi.stubGlobal(
      'URL',
      Object.assign(URL, {
        createObjectURL: vi.fn(() => 'blob:diagnostics'),
        revokeObjectURL: vi.fn(),
      }),
    )
    const downloads: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(
      function (this: HTMLAnchorElement) {
        downloads.push(`${this.download} ${this.href}`)
      },
    )
    render(
      <DiagnosticsContainer debateId={DEBATE_ID} participants={parties} />,
    )
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Diagnóstico' }))
    })
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: 'Exportar diagnóstico' }),
      )
    })

    expect(downloads).toEqual(['movilidad-diagnostics.json blob:diagnostics'])
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/debates/${DEBATE_ID}/diagnostics/export`,
      undefined,
    )
    vi.restoreAllMocks()
  })

  it('shows why the diagnostic export failed', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        url.endsWith('/diagnostics/export')
          ? new Response(JSON.stringify({ detail: 'Debate no encontrado.' }), {
              status: 404,
            })
          : new Response(JSON.stringify(data), { status: 200 }),
      ),
    )
    render(
      <DiagnosticsContainer debateId={DEBATE_ID} participants={parties} />,
    )
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Diagnóstico' }))
    })
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: 'Exportar diagnóstico' }),
      )
    })
    expect(screen.getByRole('alert').textContent).toBe(
      'No se pudo exportar el diagnóstico: Debate no encontrado.',
    )
  })

  it('shows the server error', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response(JSON.stringify({ detail: 'Debate no encontrado.' }), {
            status: 404,
          }),
      ),
    )
    render(
      <DiagnosticsContainer debateId="nope" participants={parties} />,
    )
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Diagnóstico' }))
    })
    expect(screen.getByRole('alert').textContent).toBe(
      'No se pudo cargar el diagnóstico: Debate no encontrado.',
    )
  })
})
