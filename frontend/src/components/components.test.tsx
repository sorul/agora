import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatEur } from '../api/format.ts'
import { DebateStatusBar } from './DebateStatusBar.tsx'
import { InterventionCard } from './InterventionCard.tsx'
import { SimulationNotice } from './SimulationNotice.tsx'
import { StopButton } from './StopButton.tsx'

afterEach(cleanup)

const costs = {
  total_eur: '0.0123',
  by_agent: {},
  max_cost_eur: '1',
  remaining_eur: '0.9877',
  actual_eur: '0.0123',
  estimated_eur: '0',
  has_incomplete: false,
}

describe('formatEur', () => {
  it('formats decimal strings in the Spanish locale without rounding', () => {
    expect(formatEur('0.0123')).toBe('0,0123 €')
    expect(formatEur('1')).toBe('1 €')
    expect(formatEur('1234.5')).toBe('1234,5 €')
  })
})

describe('SimulationNotice', () => {
  it('states that the debate is a simulation without verification', () => {
    render(<SimulationNotice />)

    expect(
      screen.getByText(
        'Modo simulación: partidos y portavoces ficticios. Las ' +
          'intervenciones no han sido verificadas con documentos.',
      ),
    ).toBeDefined()
  })
})

describe('DebateStatusBar', () => {
  it('shows the status, round and cost in Spanish', () => {
    render(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={2}
        totalRounds={3}
        costs={costs}
      />,
    )

    expect(screen.getByText('En curso')).toBeDefined()
    expect(screen.getByText('2 de 3')).toBeDefined()
    expect(screen.getByText('0,0123 € / 1 €')).toBeDefined()
  })

  it('explains why a debate was paused', () => {
    render(
      <DebateStatusBar
        status="paused"
        reason="budget_exhausted"
        message="Debate en pausa: presupuesto agotado."
        currentRound={1}
        totalRounds={3}
        costs={costs}
      />,
    )

    expect(screen.getByText('En pausa')).toBeDefined()
    expect(
      screen.getByText('Debate en pausa: presupuesto agotado.'),
    ).toBeDefined()
  })

  it('falls back to a Spanish label for a known reason code', () => {
    render(
      <DebateStatusBar
        status="stopped"
        reason="moderator_stop"
        message={null}
        currentRound={null}
        totalRounds={3}
        costs={null}
      />,
    )

    expect(screen.getByText('Detenido')).toBeDefined()
    expect(
      screen.getByText('El moderador ha detenido el debate.'),
    ).toBeDefined()
  })
})

describe('DebateStatusBar phase 1.1', () => {
  function bar(props: Partial<Parameters<typeof DebateStatusBar>[0]> = {}) {
    render(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={1}
        totalRounds={3}
        costs={costs}
        {...props}
      />,
    )
  }

  it('labels an interrupted debate and explains the crash', () => {
    bar({ status: 'interrupted', reason: 'server_crash' })

    expect(screen.getByText('Interrumpido')).toBeDefined()
    expect(
      screen.getByText(
        'El debate se interrumpió por un cierre inesperado del servidor.',
      ),
    ).toBeDefined()
  })

  it('matches crash reasons by prefix', () => {
    bar({ status: 'interrupted', reason: 'server_crash:checkpoint_mismatch' })

    expect(screen.getByRole('status').textContent).toMatch(
      /cierre inesperado del servidor/,
    )
  })

  it.each([
    ['failed', /terminó con errores/],
    ['stopped', /se ha detenido/],
    ['paused', /en pausa/i],
    ['interrupted', /cierre inesperado/],
  ] as const)('always explains a %s debate', (status, text) => {
    bar({ status })

    expect(screen.getByRole('status').textContent).toMatch(text)
  })

  it('separates the confirmed cost from the estimated one', () => {
    bar({
      costs: {
        ...costs,
        total_eur: '0.0163',
        actual_eur: '0.0123',
        estimated_eur: '0.0040',
        remaining_eur: '0.9837',
      },
    })

    expect(
      screen.getByText('0,0123 € (estimado: 0,0040 €) / 1 €'),
    ).toBeDefined()
    expect(screen.queryByText(/llamadas interrumpidas/)).toBeNull()
  })

  it('notes interrupted calls whose cost is estimated', () => {
    bar({
      costs: {
        ...costs,
        actual_eur: '0',
        estimated_eur: '0.0123',
        has_incomplete: true,
      },
    })

    expect(screen.getByText('0 € (estimado: 0,0123 €) / 1 €')).toBeDefined()
    expect(
      screen.getByText('Incluye llamadas interrumpidas con coste estimado'),
    ).toBeDefined()
  })
})

describe('StopButton', () => {
  it('is only rendered while the debate is running', () => {
    const onStop = vi.fn()
    const { rerender } = render(<StopButton status="created" onStop={onStop} />)

    expect(screen.queryByRole('button')).toBeNull()

    rerender(<StopButton status="running" onStop={onStop} />)
    fireEvent.click(screen.getByRole('button', { name: 'Detener debate' }))

    expect(onStop).toHaveBeenCalledOnce()
  })
})

describe('InterventionCard', () => {
  it('labels the statement as simulated and shows the speaker', () => {
    render(
      <InterventionCard
        acronym="PAL"
        displayName="Ana Alfa"
        partyName="Partido Alfa"
        roundNumber={1}
        kind="reply"
        content="Respondo a @PBE."
        mentions={['PBE']}
        streaming
      />,
    )

    expect(screen.getByText('PAL')).toBeDefined()
    expect(screen.getByText('Ana Alfa')).toBeDefined()
    expect(screen.getByText('Declaración simulada')).toBeDefined()
    expect(screen.getByText('Ronda 1 · Réplica')).toBeDefined()
    expect(screen.getByText('Se dirige a: PBE')).toBeDefined()
    expect(screen.getByText('Hablando…')).toBeDefined()
    expect(screen.queryByText(/recortada/)).toBeNull()
  })

  it('flags an intervention cut at the word limit', () => {
    render(
      <InterventionCard
        acronym="PAL"
        displayName="Ana Alfa"
        partyName="Partido Alfa"
        roundNumber={1}
        kind="opening"
        content="Una dos tres"
        mentions={[]}
        truncated
      />,
    )

    expect(
      screen.getByText('Intervención recortada al límite de palabras'),
    ).toBeDefined()
  })
})
