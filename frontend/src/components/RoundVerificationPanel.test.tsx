import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RoundVerification } from '../api/types.ts'
import { initialDebateState } from '../debate/debateReducer.ts'
import { verificationViews } from '../debate/views.ts'
import {
  attempt,
  defaults,
  detail,
  evidence,
  finding,
  parties,
  roundVerification,
} from '../test/fixtures.ts'
import {
  RoundVerificationPanel,
  type VerificationDecisionControls,
} from './RoundVerificationPanel.tsx'

afterEach(cleanup)

function panel(
  value: RoundVerification,
  decision?: VerificationDecisionControls,
) {
  const [view] = verificationViews({
    ...initialDebateState,
    debate: {
      ...detail().debate,
      config: { ...defaults, fact_check_enabled: !notApplicable(value) },
    },
    participants: parties,
    verifications: [value],
  })
  return render(<RoundVerificationPanel view={view} decision={decision} />)
}

function notApplicable(value: RoundVerification): boolean {
  return value.status === 'not_applicable'
}

function region() {
  return screen.getByRole('region', { name: /Verificación independiente/ })
}

function blocks() {
  return Array.from(region().querySelectorAll('details'))
}

describe('RoundVerificationPanel', () => {
  it('is collapsed by default, with verdict groups collapsed too', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', { status: 'supported' }),
          finding('c-2', { status: 'contradicted' }),
          finding('c-3', { status: 'contradicted' }),
          finding('c-4', { status: 'insufficient_evidence' }),
        ],
      }),
    )

    const [round, ...groups] = blocks()
    expect(round.open).toBe(false)
    expect(groups.map((g) => g.open)).toEqual([false, false, false])
    expect(
      groups.map((g) => g.querySelector('summary')?.textContent),
    ).toEqual([
      'Contradicha (2)',
      'Evidencia insuficiente (1)',
      'Respaldada (1)',
    ])
  })

  it('expands a round and a group on demand', () => {
    panel(roundVerification(1, { findings: [finding('c-1')] }))

    const [round, group] = blocks()
    fireEvent.click(round.querySelector('summary') as HTMLElement)
    fireEvent(round, new Event('toggle'))
    expect(round.open).toBe(true)
    expect(group.open).toBe(false)
  })

  it('opens the round and group a finding link points at', () => {
    window.location.hash = '#finding-c-2'
    try {
      panel(
        roundVerification(1, {
          findings: [
            finding('c-1', { status: 'supported' }),
            finding('c-2', { status: 'contradicted' }),
          ],
        }),
      )

      const [round, contradicted, supported] = blocks()
      expect(round.open).toBe(true)
      expect(contradicted.open).toBe(true)
      expect(supported.open).toBe(false)
    } finally {
      window.location.hash = ''
    }
  })

  it('never hides the moderator decision', () => {
    panel(roundVerification(1, { status: 'failed', findings: [] }), {
      pending: false,
      onRetry: vi.fn(),
      onSkip: vi.fn(),
    })

    expect(blocks()[0].open).toBe(true)
  })

  it('titles the panel with its round and the clarifying note', () => {
    panel(roundVerification(2))

    expect(
      within(region()).getByRole('heading', {
        name: 'Verificación independiente · Ronda 2',
      }),
    ).toBeDefined()
    expect(
      screen.getByText(
        'Evaluación independiente basada únicamente en los documentos ' +
          'disponibles. Una cita válida no implica que la afirmación esté ' +
          'respaldada.',
      ),
    ).toBeDefined()
  })

  it.each([
    ['pending', 'Verificando…'],
    ['completed', 'Completada'],
    ['paused', 'En pausa por presupuesto'],
    ['cancelled', 'Cancelada'],
  ] as const)('labels a %s round', (status, label) => {
    panel(roundVerification(1, { status, findings: [] }))

    expect(within(region()).getByText(label)).toBeDefined()
  })

  it('explains a failed round and never calls it completed', () => {
    panel(
      roundVerification(1, {
        status: 'failed',
        error: 'invalid_output: claim_extraction',
        findings: [],
      }),
    )

    expect(screen.getByText('No disponible (fallo)')).toBeDefined()
    expect(
      screen.getByText('El verificador devolvió una respuesta no válida.'),
    ).toBeDefined()
    expect(screen.queryByText('Completada')).toBeNull()
  })

  it('shows unknown failure codes as they are', () => {
    panel(roundVerification(1, { status: 'failed', error: 'weird' }))

    expect(screen.getByText('Motivo: weird')).toBeDefined()
  })

  it('does not apply when fact-checking is disabled', () => {
    panel(
      roundVerification(1, {
        status: 'not_applicable',
        model: null,
        cost_eur: null,
        findings: [],
      }),
    )

    expect(
      screen.getByText('No aplica: verificación desactivada'),
    ).toBeDefined()
    expect(screen.queryByText('Completada')).toBeNull()
  })

  it.each([
    ['supported', 'Respaldada'],
    ['contradicted', 'Contradicha'],
    ['insufficient_evidence', 'Evidencia insuficiente'],
    ['not_verifiable', 'No verificable'],
  ] as const)('labels a %s verdict', (status, label) => {
    panel(roundVerification(1, { findings: [finding('c-1', { status })] }))

    expect(screen.getByText(label)).toBeDefined()
  })

  it('shows the claim, party, kind, explanation and uncertainty', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', {
            party_id: 'p-beta',
            speaker_id: 'p-beta',
            kind: 'party_position',
            target_party_id: 'p-alfa',
            quote: 'Alfa quiere cerrar líneas',
            text: 'El Partido Alfa propone cerrar líneas de autobús',
            status: 'contradicted',
            explanation: 'El programa de Alfa propone ampliarlas.',
            uncertainty: 'medium',
            from_cache: true,
          }),
        ],
      }),
    )

    const item = screen.getByRole('listitem')
    expect(within(item).getByText('«Alfa quiere cerrar líneas»')).toBeDefined()
    expect(
      within(item).getByText(
        'El Partido Alfa propone cerrar líneas de autobús',
      ),
    ).toBeDefined()
    const badge = within(item).getByText('Partido Beta')
    expect(badge.className).toBe('party-badge')
    expect(badge.getAttribute('style')).toContain('#B3261E')
    expect(within(item).getByText('Partido Alfa')).toBeDefined()
    expect(within(item).getByText('Posición política')).toBeDefined()
    expect(
      within(item).getByText('El programa de Alfa propone ampliarlas.'),
    ).toBeDefined()
    expect(within(item).getByText('Incertidumbre: media')).toBeDefined()
    expect(
      within(item).getByText('resultado reutilizado (caché)'),
    ).toBeDefined()
    const verdict = within(item).getByText('Contradicha')
    expect(verdict.getAttribute('style')).toBeNull()
  })

  it('hides the normalized text when it equals the quote', () => {
    panel(
      roundVerification(1, {
        findings: [finding('c-1', { quote: 'Uno dos', text: 'uno  dos.' })],
      }),
    )

    expect(screen.getAllByText(/uno\s+dos/i)).toHaveLength(1)
    expect(screen.queryByText('resultado reutilizado (caché)')).toBeNull()
  })

  it('expands the evidence with its references and passage', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', {
            evidence: [
              evidence('E1', {
                filename: 'alfa.pdf',
                excerpt: 'Ampliaremos la red de autobuses a los barrios.',
              }),
              evidence('E2', {
                filename: 'datos.pdf',
                party_id: null,
                relation: 'context',
                excerpt: 'Datos de movilidad.',
              }),
            ],
          }),
        ],
      }),
    )

    const toggle = screen.getByRole('button', { name: 'Ver evidencia (2)' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByText(/barrios/)).toBeNull()

    fireEvent.click(toggle)

    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    const list = screen.getByRole('list', { name: 'Evidencia' })
    expect(within(list).getByText('[E1] alfa.pdf')).toBeDefined()
    expect(within(list).getByText('Partido Alfa')).toBeDefined()
    expect(within(list).getByText('Respalda')).toBeDefined()
    expect(
      within(list).getByText('Ampliaremos la red de autobuses a los barrios.'),
    ).toBeDefined()
    expect(within(list).getByText('[E2] datos.pdf')).toBeDefined()
    expect(within(list).getByText('Contexto')).toBeDefined()

    fireEvent.click(screen.getByRole('button', { name: 'Ocultar evidencia' }))
    expect(screen.queryByText(/barrios/)).toBeNull()
  })

  it('shows several claims of one intervention with different outcomes', () => {
    panel(
      roundVerification(1, {
        claim_count: 3,
        findings: [
          finding('c-1', { quote: 'Primera', status: 'supported' }),
          finding('c-2', {
            quote: 'Segunda',
            status: 'contradicted',
            evidence: [evidence('E1', { relation: 'contradicts' })],
          }),
          finding('c-3', {
            quote: 'Tercera',
            kind: 'prediction',
            status: 'not_verifiable',
            explanation: null,
            uncertainty: null,
            evidence: [],
          }),
        ],
      }),
    )

    const items = screen.getAllByRole('listitem')
    expect(items).toHaveLength(3)
    // Grouped by verdict, contradictions first.
    expect(within(items[0]).getByText('Contradicha')).toBeDefined()
    expect(within(items[1]).getByText('No verificable')).toBeDefined()
    expect(within(items[2]).getByText('Respaldada')).toBeDefined()
    expect(within(items[1]).getByText('Predicción')).toBeDefined()
    expect(within(items[1]).queryByRole('button')).toBeNull()
    for (const item of items) {
      expect(
        within(item)
          .getByRole('link', { name: 'Ver intervención' })
          .getAttribute('href'),
      ).toBe('#intervention-i-1')
    }
  })

  it('says when a completed round has no claims', () => {
    panel(roundVerification(1, { claim_count: 0, findings: [] }))

    expect(
      screen.getByText('No se han identificado afirmaciones en esta ronda.'),
    ).toBeDefined()
  })

  it('shows no rankings, scores or winners', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1'),
          finding('c-2', { party_id: 'p-beta', status: 'contradicted' }),
        ],
      }),
    )

    expect(region().textContent).not.toMatch(
      /ranking|puntuaci|ganador|credibilidad|%|\d+\s*\/\s*\d+/i,
    )
  })
})

describe('RoundVerificationPanel failures', () => {
  it.each([
    ['timeout', 'El verificador superó el tiempo máximo.'],
    ['budget', 'Presupuesto insuficiente para verificar.'],
    ['llm_error: timeout', 'El modelo de lenguaje del verificador no respondió correctamente.'],
  ])('explains the %s failure', (error, label) => {
    panel(roundVerification(1, { status: 'failed', error, findings: [] }))

    expect(screen.getByText(label)).toBeDefined()
  })

  it('explains a round paused by the budget', () => {
    panel(roundVerification(1, { status: 'paused', error: 'budget', findings: [] }))

    expect(
      screen.getByText('Presupuesto insuficiente para verificar.'),
    ).toBeDefined()
  })

  it('shows the current attempt and its history with costs', () => {
    panel(
      roundVerification(1, {
        status: 'failed',
        error: 'budget',
        attempt: 2,
        attempts: [
          attempt(1, { error: 'timeout', cost_eur: '0.0010' }),
          attempt(2, { status: 'paused', error: 'budget', cost_eur: null }),
        ],
        findings: [],
      }),
    )

    expect(screen.getByText('Intento actual: 2')).toBeDefined()
    const history = within(
      screen.getByRole('list', { name: 'Historial de intentos' }),
    ).getAllByRole('listitem')
    expect(history.map((li) => li.textContent)).toEqual([
      'Intento 1 · Fallido · El verificador superó el tiempo máximo. · 0,0010 €',
      'Intento 2 · Sin presupuesto · Presupuesto insuficiente para verificar. · coste desconocido',
    ])
  })

  it('marks a skipped round as continued without verification', () => {
    panel(roundVerification(1, { status: 'skipped', error: 'timeout', findings: [] }))

    expect(screen.getByText('Continuada sin verificación')).toBeDefined()
    expect(
      screen.getByText(
        'Motivo del fallo: El verificador superó el tiempo máximo.',
      ),
    ).toBeDefined()
    expect(screen.queryByText('Completada')).toBeNull()
  })

  it('renders a historical round without attempts', () => {
    panel(roundVerification(1))

    expect(screen.queryByText(/Intento actual/)).toBeNull()
  })

  it('retries, or skips only after confirming', () => {
    const controls = { pending: false, onRetry: vi.fn(), onSkip: vi.fn() }
    panel(
      roundVerification(2, { status: 'failed', error: 'timeout', findings: [] }),
      controls,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Reintentar verificación' }))
    expect(controls.onRetry).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Continuar sin verificar' }))
    expect(controls.onSkip).not.toHaveBeenCalled()
    expect(
      screen.getByText(
        'La ronda 2 quedará marcada como no verificada y el debate continuará.',
      ),
    ).toBeDefined()
    fireEvent.click(
      screen.getByRole('button', { name: 'Confirmar: continuar sin verificar' }),
    )
    expect(controls.onSkip).toHaveBeenCalledTimes(1)
  })

  it('disables the decision while one is being sent', () => {
    panel(
      roundVerification(1, { status: 'failed', error: 'timeout', findings: [] }),
      { pending: true, onRetry: vi.fn(), onSkip: vi.fn() },
    )

    const retry = screen.getByRole('button', { name: 'Reintentar verificación' })
    const skip = screen.getByRole('button', { name: 'Continuar sin verificar' })
    expect((retry as HTMLButtonElement).disabled).toBe(true)
    expect((skip as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText('Enviando la decisión…')).toBeDefined()
  })

  it('offers no decision without controls', () => {
    panel(roundVerification(1, { status: 'failed', error: 'timeout', findings: [] }))

    expect(screen.queryByRole('button', { name: 'Reintentar verificación' })).toBeNull()
  })
})

describe('RoundVerificationPanel findings context', () => {
  it('shows the reference and the resolution of a contradiction', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', {
            status: 'contradicted',
            ref: 'V-abc123',
            resolution: 'acknowledged',
            resolved_by_intervention_id: 'i-4',
          }),
        ],
      }),
    )

    expect(screen.getByText('V-abc123')).toBeDefined()
    expect(screen.getByText('Reconocida sin rectificar')).toBeDefined()
    expect(
      screen.getByRole('link', { name: 'Ver reconocimiento' }).getAttribute('href'),
    ).toBe('#intervention-i-4')
    expect(document.getElementById('finding-c-1')).not.toBeNull()
  })

  it('shows no resolution badge for other verdicts', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', { status: 'insufficient_evidence', resolution: 'open' }),
        ],
      }),
    )

    expect(screen.queryByText('Pendiente')).toBeNull()
  })

  it('labels the temporal flags in Spanish', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', {
            flags: ['temporal_conflict', 'undated_source', 'multiple_versions'],
          }),
        ],
      }),
    )

    const flags = within(screen.getByRole('list', { name: 'Avisos temporales' }))
    expect(flags.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Conflicto temporal entre versiones',
      'Fuente sin fecha',
      'Existen otras versiones de la fuente — revisar',
    ])
  })

  it('shows the evidence date and version, or an unknown date', () => {
    panel(
      roundVerification(1, {
        findings: [
          finding('c-1', {
            evidence: [
              evidence('E1', {
                publication_date: '2023-05-10',
                document_version: 'v2',
              }),
              evidence('E2', { publication_date: null, document_version: null }),
              // Historical evidence without the snapshot fields.
              evidence('E3'),
            ],
          }),
        ],
      }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Ver evidencia (3)' }))

    expect(screen.getByText('publicado: 2023-05-10 · versión v2')).toBeDefined()
    expect(screen.getAllByText('fecha desconocida')).toHaveLength(2)
  })

  it('renders historical findings without the new fields', () => {
    panel(roundVerification(1, { findings: [finding('c-1')] }))

    expect(screen.queryByRole('list', { name: 'Avisos temporales' })).toBeNull()
    expect(screen.getByText('Respaldada')).toBeDefined()
  })
})
