import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatEur } from '../api/format.ts'
import { citation } from '../test/fixtures.ts'
import { DebateStatusBar } from './DebateStatusBar.tsx'
import { InterventionCard } from './InterventionCard.tsx'
import { DebateNotice } from './DebateNotice.tsx'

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

describe('DebateNotice', () => {
  it('states that the statements are simulated, not official', () => {
    render(<DebateNotice />)

    expect(screen.getByRole('note').textContent).toBe(
      'Portavoces simulados: sus intervenciones no son posiciones ' +
        'oficiales de los partidos. Las intervenciones citan documentos ' +
        'locales indexados. Las afirmaciones marcadas como [sin verificar] ' +
        'no tienen respaldo documental. No se ha realizado una ' +
        'verificación independiente de los hechos.',
    )
    expect(screen.getByRole('note').textContent).not.toMatch(/modo/i)
  })

  it('mentions the independent fact-check only when it is on', () => {
    render(<DebateNotice factCheck />)

    expect(screen.getByRole('note').textContent).toMatch(
      /Tras cada ronda, un verificador independiente evalúa/,
    )
    expect(screen.getByRole('note').textContent).not.toMatch(
      /No se ha realizado/,
    )
  })
})

describe('DebateStatusBar', () => {
  it('shows the debate model when it is known', () => {
    render(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={1}
        costs={costs}
        model="Gemini Flash (recomendado)"
      />,
    )

    expect(screen.getByText('Modelo')).toBeDefined()
    expect(screen.getByText('Gemini Flash (recomendado)')).toBeDefined()
  })

  it('shows the status, round and cost in Spanish', () => {
    render(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={2}
        costs={costs}
      />,
    )

    expect(screen.getByText('En curso')).toBeDefined()
    expect(screen.getByText('2')).toBeDefined()
    expect(screen.getByText('0,0123 € / 1 €')).toBeDefined()
  })

  it('explains why a debate was paused', () => {
    render(
      <DebateStatusBar
        status="paused"
        reason="budget_exhausted"
        message="Debate en pausa: presupuesto agotado."
        currentRound={1}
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

  it('explains an automatic pause and points to Reanudar', () => {
    bar({ status: 'paused', reason: 'auto_pause' })

    expect(screen.getByRole('status').textContent).toMatch(
      /Pausa automática tras la intervención.*Reanudar/,
    )
  })

  it('explains a round ended by the moderator and points to the topic', () => {
    bar({ status: 'paused', reason: 'moderator_ended' })

    expect(screen.getByRole('status').textContent).toMatch(
      /Ronda cerrada y verificada.*pregunta.*Reanudar/,
    )
  })

  it('labels a pausing debate', () => {
    bar({ status: 'pausing', reason: 'moderator_pause' })

    expect(screen.getByText('Pausando…')).toBeDefined()
    expect(screen.getByRole('status').textContent).toMatch(
      /intervención en curso/,
    )
  })

  it('shows the remaining budget, the topic and who is speaking', () => {
    bar({
      costs: { ...costs, remaining_eur: '0.6' },
      currentTopic: 'Vivienda',
      speaking: { name: 'Partido Alfa', acronym: 'PAL', color: '#2F6FB0' },
    })

    expect(screen.getByText('Presupuesto restante')).toBeDefined()
    expect(screen.getByText('0,6 €')).toBeDefined()
    expect(screen.getByText('Tema actual')).toBeDefined()
    expect(screen.getByText('Vivienda')).toBeDefined()
    expect(screen.getByText('Interviene')).toBeDefined()
    expect(screen.getByText('Partido Alfa')).toBeDefined()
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

describe('InterventionCard', () => {
  it('labels the statement as simulated and shows the speaker', () => {
    render(
      <InterventionCard
        acronym="PAL"
        spokespersonName="Ana Alfa"
        color="#2F6FB0"
        partyName="Partido Alfa"
        roundNumber={1}
        kind="reply"
        content="Respondo a @PBE."
        mentions={['PBE']}
        streaming
      />,
    )

    expect(screen.getByText('@PAL')).toBeDefined()
    expect(
      screen.getByRole('heading', { level: 3, name: 'Partido Alfa' }),
    ).toBeDefined()
    expect(screen.getByText('Ana Alfa')).toBeDefined()
    expect(screen.getByText('Ronda 1 · Réplica')).toBeDefined()
    expect(screen.getByText('Se dirige a: PBE')).toBeDefined()
    expect(screen.getByText('Hablando…')).toBeDefined()
    expect(screen.queryByText(/recortada/)).toBeNull()
  })

  it('flags an intervention cut at the word limit', () => {
    render(
      <InterventionCard
        acronym="PAL"
        spokespersonName="Ana Alfa"
        color="#2F6FB0"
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

describe('InterventionCard grounding', () => {
  function card(
    props: Partial<Parameters<typeof InterventionCard>[0]> = {},
  ) {
    return render(
      <InterventionCard
        acronym="PAL"
        spokespersonName="Ana Alfa"
        color="#2F6FB0"
        partyName="Partido Alfa"
        roundNumber={1}
        kind="opening"
        content="Ampliaremos el autobús [F1]."
        mentions={[]}
        evidenceStatus="supported"
        {...props}
      />,
    )
  }

  it.each([
    ['supported', 'Con respaldo documental'],
    ['unsupported', 'Sin respaldo documental'],
    ['no_evidence', 'Sin evidencia disponible'],
  ] as const)('labels %s evidence', (status, label) => {
    card({ evidenceStatus: status })

    expect(screen.getByText(label)).toBeDefined()
  })

  it('shows no evidence badge before the status is known', () => {
    card({ evidenceStatus: null })

    expect(screen.queryByText(/respaldo documental/)).toBeNull()
  })

  it('lists citations with the page only when it is known', () => {
    card({
      citations: [
        citation('doc-1:0001', { page: 4 }),
        citation('doc-2:0003', {
          document_id: 'doc-2',
          filename: 'notas.md',
          page: null,
          section: 'Movilidad',
        }),
      ],
    })

    const items = within(
      screen.getByRole('list', { name: 'Fuentes citadas' }),
    ).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(within(items[0]).getByText('programa.pdf · pág. 4')).toBeDefined()
    expect(within(items[1]).getByText('notas.md · Movilidad')).toBeDefined()
    expect(items[1].textContent).not.toMatch(/pág\./)
  })

  it('highlights claims without documentary support', () => {
    const { container } = card({
      content: 'El metro es caro [sin verificar]. Lo ampliaremos [F1].',
      evidenceStatus: 'supported',
    })

    const marks = container.querySelectorAll('mark.unverified')
    expect(marks).toHaveLength(1)
    expect(marks[0].textContent).toBe('sin verificar')
  })

  it('links [Fn] markers to their citation, stored or inferred', () => {
    const { container } = card({
      anchorId: 'turn-1',
      content: 'Más centros [F2] y menos listas [F1, F9].',
      invalidMarkers: ['[F9]'],
      citations: [
        citation('doc-1:0002', { page: 35, marker: 'F2' }),
        // Historical row: its marker is inferred from the text order.
        citation('doc-1:0001', { page: 4 }),
      ],
    })

    const second = screen.getByRole('link', {
      name: 'Fuente F2: programa.pdf · pág. 35',
    })
    expect(second.textContent).toBe('F2')
    expect(second.closest('sup')).not.toBeNull()
    const target = second.getAttribute('href')?.slice(1) ?? ''
    const item = globalThis.document.getElementById(target)
    expect(item?.textContent).toContain('[F2]')
    expect(item?.textContent).toContain('pág. 35')
    const first = screen.getByRole('link', {
      name: 'Fuente F1: programa.pdf · pág. 4',
    })
    expect(first.getAttribute('title')).toContain('«')
    // An invalid marker stays visible as text, never a link.
    expect(screen.queryByRole('link', { name: /F9/ })).toBeNull()
    expect(container.querySelector('.content')?.textContent).toContain('[F9]')
  })

  it('keeps a marker without a citation as plain text', () => {
    card({ content: 'Texto [F1].', citations: [] })

    expect(screen.queryByRole('link', { name: /F1/ })).toBeNull()
    expect(screen.getByText('[F1]')).toBeDefined()
  })

  it('notes discarded invalid references', () => {
    card({ invalidMarkers: ['[F9]', '[F12]'] })

    expect(
      screen.getByText('Referencias no válidas descartadas: [F9], [F12]'),
    ).toBeDefined()
  })

  it('requests a passage when a citation is expanded', () => {
    const onRequestPassage = vi.fn()
    const first = citation('doc-1:0001')
    const { rerender } = card({ citations: [first], onRequestPassage })

    fireEvent.click(screen.getByRole('button', { name: 'Ver fragmento' }))

    expect(onRequestPassage).toHaveBeenCalledWith(first)

    rerender(
      <InterventionCard
        acronym="PAL"
        spokespersonName="Ana Alfa"
        color="#2F6FB0"
        partyName="Partido Alfa"
        roundNumber={1}
        kind="opening"
        content="Texto [F1]."
        mentions={[]}
        evidenceStatus="supported"
        citations={[first]}
        passages={{
          'doc-1:0001': {
            status: 'loaded',
            chunk: {
              document_id: 'doc-1',
              chunk_id: 'doc-1:0001',
              filename: 'programa.pdf',
              index: 1,
              page: 4,
              section: null,
              text: 'Texto completo del fragmento.',
            },
          },
        }}
        onRequestPassage={onRequestPassage}
      />,
    )

    expect(screen.getByText('Texto completo del fragmento.')).toBeDefined()
    expect(
      screen.getByText('Documento local: programa.pdf · pág. 4'),
    ).toBeDefined()
  })
})
