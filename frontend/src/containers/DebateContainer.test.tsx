import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FakeWebSocket } from '../test/fakeWebSocket.ts'
import {
  DEBATE_ID,
  attempt,
  citation,
  completed,
  detail,
  errorEvent,
  finding,
  intervention,
  rejected,
  roundVerification,
  roundStarted,
  snapshot,
  started,
  statusEvent,
  token,
  verified,
} from '../test/fixtures.ts'
import { DebateContainer } from './DebateContainer.tsx'

function latestSocket() {
  return FakeWebSocket.latest()
}

beforeEach(() => {
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function running(seq: number) {
  return snapshot(seq, {
    debate: { ...detail().debate, status: 'running' },
  })
}

describe('DebateContainer', () => {
  it('connects to the debate socket and starts a new debate once', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()

    expect(socket.url).toMatch(/\/ws\/debates\/debate-1$/)

    socket.receive(snapshot(0))
    socket.receive(snapshot(0))

    expect(socket.sent).toMatchObject([
      { type: 'start', expected_status: 'created' },
    ])
    expect(socket.sent).toHaveLength(1)
  })

  it('does not start a debate that is already running', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(3))

    expect(socket.sent).toEqual([])
  })

  it('sends stop when the moderator presses the stop button', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))

    fireEvent.click(screen.getByRole('button', { name: 'Detener debate' }))

    expect(socket.sent).toMatchObject([
      { type: 'stop', expected_status: 'running' },
    ])
  })

  it('streams live text and then shows the stored intervention', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(started(1, 'i-1'))
    socket.receive(token(2, 'i-1', 'Buenos días'))

    expect(screen.getByText('Buenos días')).toBeDefined()
    expect(screen.getByText('Hablando…')).toBeDefined()

    socket.receive(completed(3, intervention('i-1', 'Buenos días, @PBE.', {
      addressed_to: ['p-beta'],
    })))

    const content = screen.getByText(
      (_, element) =>
        element?.classList.contains('content') === true &&
        element.textContent === 'Buenos días, @PBE.',
    )
    expect(content.querySelector('abbr.mention')?.getAttribute('title'))
      .toBe('Partido Beta')
    expect(screen.queryByText('Hablando…')).toBeNull()
    expect(screen.getByText('Se dirige a: PBE')).toBeDefined()
  })

  it('reconnects with backoff after a close and resyncs from the snapshot', () => {
    vi.useFakeTimers()
    render(<DebateContainer debateId={DEBATE_ID} />)
    const first = latestSocket()
    first.open()
    first.receive(running(0))
    first.serverClose(1013)

    expect(screen.getByRole('alert').textContent).toMatch(
      /Reconectando \(intento 1 de 8\)/,
    )
    act(() => {
      vi.advanceTimersByTime(500)
    })
    const second = latestSocket()
    second.open()
    second.receive(running(5))

    expect(FakeWebSocket.instances).toHaveLength(2)
    expect(screen.queryByRole('alert')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Detener debate' }))
    expect(first.sent).toEqual([])
    expect(second.sent).toMatchObject([{ type: 'stop' }])
  })

  it('never starts a debate twice across reconnects', () => {
    vi.useFakeTimers()
    render(<DebateContainer debateId={DEBATE_ID} />)
    const first = latestSocket()
    first.open()
    first.receive(snapshot(0))
    first.serverClose(1006)
    act(() => {
      vi.advanceTimersByTime(500)
    })
    const second = latestSocket()
    second.open()
    second.receive(snapshot(1))

    expect(first.sent).toMatchObject([{ type: 'start' }])
    expect(second.sent).toEqual([])
  })

  it('offers a manual retry once reconnecting gives up', () => {
    vi.useFakeTimers()
    render(<DebateContainer debateId={DEBATE_ID} />)
    latestSocket().fail()
    for (let attempt = 1; attempt <= 8; attempt++) {
      act(() => {
        vi.advanceTimersByTime(10_000)
      })
      latestSocket().fail()
    }

    expect(screen.getByRole('alert').textContent).toMatch(
      /No se pudo recuperar la conexión/,
    )
    const created = FakeWebSocket.instances.length
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }))

    expect(FakeWebSocket.instances).toHaveLength(created + 1)
  })

  it('shows server errors to the moderator', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive({
      type: 'error',
      debate_id: DEBATE_ID,
      intervention_id: null,
      seq: null,
      payload: { code: 'debate_not_found', message: 'El debate no existe.' },
    })
    socket.serverClose(4404)

    expect(screen.getByRole('alert').textContent).toBe('El debate no existe.')
  })

  it('lets the moderator dismiss a noncritical server error', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive({
      type: 'error',
      debate_id: DEBATE_ID,
      intervention_id: null,
      seq: null,
      payload: { code: 'not_running', message: 'El debate no está en marcha.' },
    })

    expect(screen.getByRole('alert').textContent).toMatch(/no está en marcha/)
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar' }))

    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('keeps an unknown debate alert without a dismiss button', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive({
      type: 'error',
      debate_id: DEBATE_ID,
      intervention_id: null,
      seq: null,
      payload: { code: 'debate_not_found', message: 'El debate no existe.' },
    })
    socket.serverClose(4404)

    expect(screen.queryByRole('button', { name: 'Cerrar' })).toBeNull()
  })

  it('clears the connection alert only once the snapshot arrives', () => {
    vi.useFakeTimers()
    render(<DebateContainer debateId={DEBATE_ID} />)
    const first = latestSocket()
    first.open()
    first.receive(running(0))
    first.serverClose(1006)
    act(() => {
      vi.advanceTimersByTime(500)
    })
    const second = latestSocket()
    second.open()

    expect(screen.getByRole('alert').textContent).toMatch(/Reconectando/)

    second.receive(running(4))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows a stop that could not be sent until the snapshot is back', () => {
    vi.useFakeTimers()
    render(<DebateContainer debateId={DEBATE_ID} />)
    const first = latestSocket()
    first.open()
    first.receive(running(0))
    first.serverClose(1006)

    fireEvent.click(screen.getByRole('button', { name: 'Detener debate' }))
    expect(
      screen.getAllByRole('alert').map((a) => a.textContent).join(' '),
    ).toMatch(/No se pudo enviar la orden de detener/)

    act(() => {
      vi.advanceTimersByTime(500)
    })
    latestSocket().open()
    latestSocket().receive(running(4))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('marks truncated interventions from the snapshot', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(4, {
        debate: { ...detail().debate, status: 'finished' },
        interventions: [intervention('i-1', 'Uno dos', { truncated: true })],
      }),
    )

    expect(
      screen.getByText('Intervención recortada al límite de palabras'),
    ).toBeDefined()
  })
})

describe('DebateContainer documentary mode', () => {
  function documentarySnapshot() {
    return snapshot(5, {
      debate: {
        ...detail().debate,
        status: 'finished',
        config: { ...detail().debate.config, grounding_mode: 'documentary' },
      },
      interventions: [
        intervention('i-1', 'Ampliaremos el autobús [F1].', {
          citations: [citation('doc-1:0001')],
          evidence_status: 'supported',
        }),
      ],
    })
  }

  function stubChunk(response: () => Response) {
    const fetchMock = vi.fn(async () => response())
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  function connect() {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentarySnapshot())
  }

  it('shows the documentary notice and evidence badge', () => {
    connect()

    expect(screen.getByRole('note').textContent).toMatch(/^Modo documental/)
    expect(screen.getByText('Con respaldo documental')).toBeDefined()
    expect(screen.queryByText('Declaración simulada')).toBeNull()
  })

  it('loads the cited passage from the local index', async () => {
    const fetchMock = stubChunk(
      () =>
        new Response(
          JSON.stringify({
            document_id: 'doc-1',
            chunk_id: 'doc-1:0001',
            filename: 'programa.pdf',
            index: 1,
            page: 4,
            section: null,
            text: 'Ampliaremos la red de autobuses urbanos a todos los barrios.',
          }),
          { status: 200 },
        ),
    )
    connect()

    fireEvent.click(screen.getByRole('button', { name: 'Ver fragmento' }))

    expect(
      await screen.findByText(
        'Ampliaremos la red de autobuses urbanos a todos los barrios.',
      ),
    ).toBeDefined()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/documents/doc-1/chunks/' + encodeURIComponent('doc-1:0001'),
      undefined,
    )
  })

  it('explains a passage that is no longer indexed', async () => {
    stubChunk(
      () =>
        new Response(JSON.stringify({ detail: 'Fragmento no encontrado.' }), {
          status: 404,
        }),
    )
    connect()

    fireEvent.click(screen.getByRole('button', { name: 'Ver fragmento' }))

    expect(
      await screen.findByText('El fragmento ya no está disponible en el índice.'),
    ).toBeDefined()
  })
})

describe('DebateContainer round verifications', () => {
  function documentaryRunning(seq: number, overrides = {}) {
    return snapshot(seq, {
      debate: {
        ...detail().debate,
        status: 'running',
        config: { ...detail().debate.config, grounding_mode: 'documentary' },
      },
      interventions: [
        intervention('i-1', 'Ampliaremos el autobús [F1].', {
          citations: [citation('doc-1:0001')],
          evidence_status: 'supported',
        }),
        intervention('i-2', 'Segunda ronda.', { round_number: 2 }),
      ],
      ...overrides,
    })
  }

  function connect(first = documentaryRunning(5)) {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(first)
    return socket
  }

  function panelOf(round: number) {
    return screen.queryByRole('region', {
      name: `Verificación independiente · Ronda ${round}`,
    })
  }

  it('shows a round.verified event after the round interventions', () => {
    const socket = connect()
    expect(panelOf(1)).toBeNull()

    socket.receive(
      verified(
        6,
        roundVerification(1, {
          findings: [
            finding('c-1', {
              status: 'contradicted',
              explanation: 'El documento dice lo contrario.',
            }),
          ],
        }),
      ),
    )

    const panel = panelOf(1)!
    expect(panel).not.toBeNull()
    expect(screen.getByText('Contradicha')).toBeDefined()
    expect(screen.getByText('El documento dice lo contrario.')).toBeDefined()
    // Citation validation stays a separate, labelled badge.
    expect(screen.getByText('Con respaldo documental').textContent).toBe(
      'Validación de citas: Con respaldo documental',
    )
    const cards = screen.getAllByRole('article')
    expect(
      cards[0].compareDocumentPosition(panel) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(
      panel.compareDocumentPosition(cards[1]) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(cards[0].id).toBe('intervention-i-1')
  })

  it('replaces a pending verification and ignores its replay', () => {
    const socket = connect(
      documentaryRunning(5, {
        verifications: [
          roundVerification(1, { status: 'pending', findings: [] }),
        ],
      }),
    )
    expect(screen.getByText('Verificando…')).toBeDefined()

    const done = verified(6, roundVerification(1))
    socket.receive(done)
    socket.receive(done)

    expect(screen.queryByText('Verificando…')).toBeNull()
    expect(screen.getAllByText('Completada')).toHaveLength(1)
    expect(screen.getAllByText('Respaldada')).toHaveLength(1)
  })

  it('renders a historical debate without verifications', () => {
    connect(
      snapshot(3, {
        debate: { ...detail().debate, status: 'finished' },
        interventions: [intervention('i-1', 'Hola.')],
        verifications: [],
      }),
    )

    expect(screen.getByText('Hola.')).toBeDefined()
    expect(screen.queryByText(/Verificación independiente/)).toBeNull()
  })

  it('marks simulation rounds as not applicable', () => {
    connect(
      snapshot(3, {
        debate: { ...detail().debate, status: 'running' },
        interventions: [intervention('i-1', 'Hola.')],
        verifications: [
          roundVerification(1, {
            status: 'not_applicable',
            model: null,
            cost_eur: null,
            findings: [],
          }),
        ],
      }),
    )

    expect(screen.getByText('No aplica en modo simulación')).toBeDefined()
    expect(screen.queryByText('Completada')).toBeNull()
  })
})

const AWAITING_MESSAGE =
  'La verificación de la ronda 1 falló: el verificador superó el tiempo máximo.'

function documentaryRunning(seq: number, rounds = 3) {
  return snapshot(seq, {
    debate: {
      ...detail().debate,
      status: 'running',
      config: { ...detail().debate.config, grounding_mode: 'documentary', rounds },
    },
    rounds: [
      {
        number: 1,
        status: 'completed',
        started_at: '2026-11-17T10:00:00Z',
        ended_at: '2026-11-17T10:03:00Z',
      },
    ],
    interventions: [intervention('i-1', 'Ampliaremos el autobús.')],
  })
}

function failRound(
  socket: FakeWebSocket,
  seq: number,
  roundNumber = 1,
  error = 'timeout',
) {
  socket.receive(
    verified(
      seq,
      roundVerification(roundNumber, {
        status: 'failed',
        error,
        attempt: 1,
        attempts: [attempt(1, { error })],
        findings: [],
      }),
    ),
  )
  socket.receive(
    statusEvent(
      seq + 1,
      'awaiting_verification',
      'verification_failed',
      AWAITING_MESSAGE,
    ),
  )
  socket.receive(
    errorEvent(seq + 2, 'verification_failed', AWAITING_MESSAGE, {
      round_number: roundNumber,
      error,
    }),
  )
}

function button(name: string) {
  return screen.getByRole('button', { name }) as HTMLButtonElement
}

describe('DebateContainer verification failures', () => {
  it('waits for the moderator, retries and continues with the next round', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentaryRunning(1))
    failRound(socket, 2)

    expect(
      screen.getByText('Esperando decisión sobre la verificación'),
    ).toBeDefined()
    expect(screen.getAllByText(AWAITING_MESSAGE)).toHaveLength(1)
    expect(
      screen.getByText('El verificador superó el tiempo máximo.'),
    ).toBeDefined()
    expect(screen.queryByRole('button', { name: 'Detener debate' })).toBeNull()

    fireEvent.click(button('Reintentar verificación'))
    expect(socket.sent).toMatchObject([
      { type: 'retry_verification', expected_status: 'awaiting_verification' },
    ])
    // No double submit while the server has not answered.
    expect(button('Reintentar verificación').disabled).toBe(true)
    fireEvent.click(button('Reintentar verificación'))
    expect(socket.sent).toHaveLength(1)

    socket.receive(statusEvent(5, 'running'))
    expect(screen.queryByRole('button', { name: 'Reintentar verificación' })).toBeNull()
    // The moderator can still stop the debate during the retry.
    expect(button('Detener debate')).toBeDefined()

    socket.receive(
      verified(
        6,
        roundVerification(1, {
          attempt: 2,
          attempts: [attempt(1), attempt(2, { status: 'completed', error: null })],
        }),
      ),
    )
    socket.receive(roundStarted(7, 2))

    expect(screen.getByText('Completada')).toBeDefined()
    expect(screen.getByText('Intento actual: 2')).toBeDefined()
    expect(screen.getByText('2 de 3')).toBeDefined()
  })

  it('continues without verifying after confirmation', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentaryRunning(1))
    failRound(socket, 2)

    fireEvent.click(button('Continuar sin verificar'))
    expect(socket.sent).toEqual([])
    fireEvent.click(button('Confirmar: continuar sin verificar'))
    expect(socket.sent).toMatchObject([
      { type: 'skip_verification', expected_status: 'awaiting_verification' },
    ])

    socket.receive(
      verified(
        5,
        roundVerification(1, {
          status: 'skipped',
          error: 'timeout',
          attempt: 1,
          attempts: [attempt(1)],
          findings: [],
        }),
      ),
    )
    socket.receive(statusEvent(6, 'running'))
    socket.receive(roundStarted(7, 2))

    expect(screen.getByText('Continuada sin verificación')).toBeDefined()
    expect(screen.queryByText('Completada')).toBeNull()
    expect(screen.getByText('2 de 3')).toBeDefined()
  })

  it('never shows a failed final round as finished or verified', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentaryRunning(1, 1))
    failRound(socket, 2, 1, 'invalid_output: claim_extraction')

    expect(screen.queryByText('Finalizado')).toBeNull()
    expect(screen.queryByText('Completada')).toBeNull()
    expect(screen.getByText('No disponible (fallo)')).toBeDefined()
    expect(button('Reintentar verificación').disabled).toBe(false)
  })

  it('shows a rejected decision and enables the buttons again', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentaryRunning(1))
    failRound(socket, 2)

    fireEvent.click(button('Reintentar verificación'))
    expect(button('Reintentar verificación').disabled).toBe(true)
    const [sent] = socket.sent as { command_id: string }[]
    socket.receive(
      rejected(
        sent.command_id,
        'retry_verification',
        'not_awaiting_verification',
        'El debate no está esperando una decisión sobre la verificación.',
      ),
    )

    expect(
      screen.getByText(
        'El debate no está esperando una decisión sobre la verificación.',
      ),
    ).toBeDefined()
    expect(button('Reintentar verificación').disabled).toBe(false)
  })

  it('reports a decision that could not be sent while disconnected', () => {
    vi.useFakeTimers()
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentaryRunning(1))
    failRound(socket, 2)
    socket.fail()

    fireEvent.click(button('Reintentar verificación'))

    expect(socket.sent).toEqual([])
    expect(
      screen.getByText(/No se pudo enviar la decisión sobre la verificación/),
    ).toBeDefined()
  })

  it('restores the awaiting decision from a snapshot', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(4, {
        debate: {
          ...detail().debate,
          status: 'awaiting_verification',
          status_reason: 'verification_failed',
        },
        verifications: [
          roundVerification(1, { status: 'paused', error: 'budget', findings: [] }),
        ],
      }),
    )

    expect(
      screen.getByText(/El debate no continuará hasta que el moderador decida/),
    ).toBeDefined()
    expect(button('Reintentar verificación').disabled).toBe(false)
    expect(socket.sent).toEqual([])
  })
})

describe('DebateContainer pending contradictions', () => {
  const contradiction = finding('c-1', {
    status: 'contradicted',
    ref: 'V-abc123',
    resolution: 'open',
    intervention_id: 'i-1',
    quote: 'El metro es gratis',
  })

  function withContradiction(seq: number) {
    return snapshot(seq, {
      debate: {
        ...detail().debate,
        status: 'running',
        config: { ...detail().debate.config, grounding_mode: 'documentary' },
      },
      interventions: [intervention('i-1', 'El metro es gratis.')],
      verifications: [roundVerification(1, { findings: [contradiction] })],
    })
  }

  it('lists a pending contradiction until it is corrected', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(withContradiction(1))

    const section = screen.getByRole('region', {
      name: 'Contradicciones pendientes',
    })
    const pending = within(section).getByRole('list', { name: 'Pendientes' })
    expect(within(pending).getByText('V-abc123')).toBeDefined()
    expect(within(pending).getByText('Ronda 1')).toBeDefined()
    expect(within(pending).getByText('Partido Alfa')).toBeDefined()
    expect(within(pending).getByText('«El metro es gratis»')).toBeDefined()
    expect(within(pending).getByText('Pendiente')).toBeDefined()
    expect(
      within(pending)
        .getByRole('link', { name: 'Ver verificación' })
        .getAttribute('href'),
    ).toBe('#finding-c-1')

    socket.receive(
      intervention2Completed(2, 'Me corrijo [RECTIFICO V-abc123].'),
    )
    socket.receive({
      type: 'claim.resolved',
      debate_id: DEBATE_ID,
      intervention_id: 'i-2',
      seq: 3,
      payload: {
        claim_id: 'c-1',
        ref: 'V-abc123',
        round_number: 1,
        speaker_id: 'p-alfa',
        resolution: 'corrected',
        resolved_by_intervention_id: 'i-2',
        resolved_at: '2026-11-17T10:20:00Z',
      },
    })

    expect(within(section).getByText('No hay contradicciones pendientes.')).toBeDefined()
    fireEvent.click(within(section).getByRole('button', { name: 'Ver rectificadas' }))
    const corrected = within(section).getByRole('list', { name: 'Rectificadas' })
    expect(
      within(corrected)
        .getByRole('link', { name: 'Ver rectificación' })
        .getAttribute('href'),
    ).toBe('#intervention-i-2')

    // The marker in the intervention is a chip linking to the finding.
    const chip = screen.getByRole('link', { name: 'Rectificación V-abc123' })
    expect(chip.getAttribute('href')).toBe('#finding-c-1')
    expect(chip.getAttribute('title')).toBe('[RECTIFICO V-abc123]')
  })

  it('collapses the section', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(withContradiction(1))

    const toggle = screen.getByRole('button', { name: 'Contradicciones pendientes' })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('list', { name: 'Pendientes' })).toBeNull()
  })

  it('shows no section without verifications', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(1))

    expect(
      screen.queryByRole('region', { name: 'Contradicciones pendientes' }),
    ).toBeNull()
  })
})

function intervention2Completed(seq: number, content: string) {
  return completed(seq, {
    ...intervention('i-2', content),
    round_number: 2,
    sequence: 3,
  })
}
