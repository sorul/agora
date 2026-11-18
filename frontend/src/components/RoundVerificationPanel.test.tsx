import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { RoundVerification } from '../api/types.ts'
import { initialDebateState } from '../debate/debateReducer.ts'
import { verificationViews } from '../debate/views.ts'
import {
  defaults,
  detail,
  evidence,
  finding,
  parties,
  roundVerification,
} from '../test/fixtures.ts'
import { RoundVerificationPanel } from './RoundVerificationPanel.tsx'

afterEach(cleanup)

function panel(
  value: RoundVerification,
  mode: 'simulation' | 'documentary' = 'documentary',
) {
  const [view] = verificationViews({
    ...initialDebateState,
    debate: {
      ...detail().debate,
      config: { ...defaults, grounding_mode: mode },
    },
    participants: parties,
    verifications: [value],
  })
  return render(<RoundVerificationPanel view={view} />)
}

function region() {
  return screen.getByRole('region', { name: /Verificación independiente/ })
}

describe('RoundVerificationPanel', () => {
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

  it('does not apply in simulation mode', () => {
    panel(
      roundVerification(1, {
        status: 'not_applicable',
        model: null,
        cost_eur: null,
        findings: [],
      }),
      'simulation',
    )

    expect(screen.getByText('No aplica en modo simulación')).toBeDefined()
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
    expect(within(items[0]).getByText('Respaldada')).toBeDefined()
    expect(within(items[1]).getByText('Contradicha')).toBeDefined()
    expect(within(items[2]).getByText('No verificable')).toBeDefined()
    expect(within(items[2]).getByText('Predicción')).toBeDefined()
    expect(within(items[2]).queryByRole('button')).toBeNull()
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
