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
  models,
  rejected,
  accepted,
  budgetUpdated,
  roundVerification,
  roundStarted,
  snapshot,
  started,
  statusEvent,
  token,
  verified,
  directedQuestion,
  questionUpdated,
  challenge,
  challengeEvent,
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

function stopDebate() {
  fireEvent.click(screen.getByRole('button', { name: 'Detener debate' }))
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirmar: detener debate' }),
  )
}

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

  it('names the debate model from the catalog', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(models))),
    )
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    const base = detail().debate
    socket.receive(
      snapshot(0, {
        debate: {
          ...base,
          status: 'running',
          config: { ...base.config, model: 'gemini/gemini-flash-latest' },
        },
      }),
    )

    expect(
      await screen.findByText('Gemini Flash (recomendado)'),
    ).toBeDefined()
  })

  it('falls back to the model id when the catalog is unavailable', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    const base = detail().debate
    socket.receive(
      snapshot(0, {
        debate: {
          ...base,
          status: 'running',
          config: { ...base.config, model: 'gemini/old-model' },
        },
      }),
    )

    expect(screen.getByText('gemini/old-model')).toBeDefined()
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

    stopDebate()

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

    stopDebate()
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

    stopDebate()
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

describe('DebateContainer grounding', () => {
  function documentarySnapshot() {
    return snapshot(5, {
      debate: {
        ...detail().debate,
        status: 'finished',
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

  it('shows the simulated-statements notice and evidence badge', () => {
    connect()

    expect(screen.getByRole('note').textContent).toMatch(
      /^Portavoces simulados: sus intervenciones no son posiciones oficiales/,
    )
    expect(screen.getByText('Con respaldo documental')).toBeDefined()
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

  it('marks rounds without fact-checking as not applicable', () => {
    connect(
      snapshot(3, {
        debate: {
          ...detail().debate,
          status: 'running',
          config: { ...detail().debate.config, fact_check_enabled: false },
        },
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

    expect(
      screen.getByText('No aplica: verificación desactivada'),
    ).toBeDefined()
    expect(screen.queryByText('Completada')).toBeNull()
  })
})

const AWAITING_MESSAGE =
  'La verificación de la ronda 1 falló: el verificador superó el tiempo máximo.'

function documentaryRunning(seq: number) {
  return snapshot(seq, {
    debate: {
      ...detail().debate,
      status: 'running',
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
    // A debate waiting for the moderator can still be stopped.
    expect(button('Detener debate').disabled).toBe(false)
    expect(button('Pausar').disabled).toBe(true)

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
    expect(screen.getByText('2')).toBeDefined()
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
    expect(screen.getByText('2')).toBeDefined()
  })

  it('never shows a failed final round as finished or verified', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(documentaryRunning(1))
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

describe('DebateContainer moderator controls', () => {
  function sentCommands(socket: FakeWebSocket) {
    return socket.sent as Record<string, unknown>[]
  }

  it('pauses, waits for the ack and then resumes', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))

    fireEvent.click(button('Pausar'))
    const [pause] = sentCommands(socket)
    expect(pause).toMatchObject({ type: 'pause', expected_status: 'running' })
    expect(pause.command_id).toEqual(expect.any(String))
    expect(button('Pausar').disabled).toBe(true)
    expect(screen.getByText(/Enviando «Pausar»/)).toBeDefined()
    // Nothing claims success before the ack.
    expect(screen.queryByText(/Confirmado por el servidor/)).toBeNull()

    socket.receive(statusEvent(1, 'pausing', 'moderator_pause'))
    expect(screen.getByText('Pausando…')).toBeDefined()
    socket.receive(statusEvent(2, 'paused', 'moderator_pause'))
    socket.receive(accepted(String(pause.command_id), 'pause'))

    expect(screen.getByText('Confirmado por el servidor: Pausar.')).toBeDefined()
    expect(screen.getByText('En pausa')).toBeDefined()
    expect(screen.getByText('Debate en pausa por el moderador.')).toBeDefined()

    fireEvent.click(button('Reanudar'))
    expect(sentCommands(socket)[1]).toMatchObject({
      type: 'resume',
      expected_status: 'paused',
    })
  })

  it('shows a rejected command and enables the control again', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))

    fireEvent.click(button('Pausar'))
    const [pause] = sentCommands(socket)
    socket.receive(
      rejected(
        String(pause.command_id),
        'pause',
        'stale_command',
        'El estado del debate ha cambiado.',
      ),
    )
    socket.receive(rejected(String(pause.command_id), 'pause', 'x', 'Duplicado'))

    expect(screen.getByRole('alert').textContent).toMatch(
      'El estado del debate ha cambiado.',
    )
    expect(screen.queryByText('Duplicado')).toBeNull()
    expect(button('Pausar').disabled).toBe(false)
  })

  it('raises the budget of a debate paused by the budget', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(3, {
        debate: {
          ...detail().debate,
          status: 'paused',
          status_reason: 'budget_exhausted',
        },
      }),
    )

    fireEvent.change(screen.getByLabelText('Nuevo presupuesto máximo (€)'), {
      target: { value: '2,5' },
    })
    fireEvent.click(button('Actualizar presupuesto'))

    const [budget] = sentCommands(socket)
    expect(budget).toEqual({
      type: 'set_budget',
      command_id: expect.any(String),
      payload: { max_cost_eur: 2.5 },
    })
    socket.receive(
      budgetUpdated(4, {
        max_cost_eur: '2.5',
        committed_eur: '1',
        remaining_eur: '1.5',
        command_id: String(budget.command_id),
      }),
    )
    socket.receive(accepted(String(budget.command_id), 'set_budget'))

    const figures = screen.getByRole('group', { name: 'Presupuesto' })
    expect(figures.textContent).toMatch(/Presupuesto máximo2,5 €/)
    expect(figures.textContent).toMatch(/Restante1,5 €/)
    // Raising the budget never resumes by itself.
    expect(button('Reanudar').disabled).toBe(false)
  })

  it('validates the budget against the live committed amount and the cap', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(3, {
        debate: {
          ...detail().debate,
          status: 'paused',
          status_reason: 'budget_exhausted',
        },
        costs: {
          ...detail().costs,
          total_eur: '0.4',
          committed_eur: '0.65',
          remaining_eur: '0.35',
          max_budget_cap_eur: '50',
        },
      }),
    )
    const field = screen.getByLabelText('Nuevo presupuesto máximo (€)')

    const figures = screen.getByRole('group', { name: 'Presupuesto' })
    expect(figures.textContent).toMatch(/Gastado \(comprometido\)0,65 €/)
    fireEvent.change(field, { target: { value: '0,5' } })
    fireEvent.click(button('Actualizar presupuesto'))
    expect(screen.getByText(/comprometido \(0,65 €\)/)).toBeDefined()
    fireEvent.change(field, { target: { value: '60' } })
    fireEvent.click(button('Actualizar presupuesto'))
    expect(screen.getByText(/máximo permitido por el servidor/)).toBeDefined()
    expect(sentCommands(socket)).toEqual([])
  })

  it('sends a moderator message addressed to one party', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))

    fireEvent.change(screen.getByLabelText('Destinatario'), {
      target: { value: 'p-alfa' },
    })
    fireEvent.change(screen.getByLabelText('Mensaje del moderador'), {
      target: { value: '¿Y el coste?' },
    })
    fireEvent.click(button('Enviar mensaje'))

    expect(sentCommands(socket)).toEqual([
      {
        type: 'moderator_message',
        command_id: expect.any(String),
        payload: {
          text: '¿Y el coste?',
          addressed_to: 'p-alfa',
          message_kind: 'question',
        },
      },
    ])
  })

  it('hides the controls of an ended debate', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(3, { debate: { ...detail().debate, status: 'finished' } }),
    )

    expect(screen.queryByRole('region', { name: 'Controles del moderador' }))
      .toBeNull()
  })
})

describe('DebateContainer moderation display', () => {
  function moderatorMessage(seq: number, overrides = {}) {
    return completed(
      seq,
      intervention('m-1', 'Concrete la cifra, por favor.', {
        speaker_id: 'moderator',
        kind: 'moderator',
        sequence: 2,
        message_kind: 'challenge',
        addressed_to: ['p-beta'],
        ...overrides,
      }),
    )
  }

  it('shows a moderator message apart from the party cards', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(completed(1, intervention('i-1', 'Hola.')))
    socket.receive(moderatorMessage(2))

    const message = screen
      .getByText('Concrete la cifra, por favor.')
      .closest('article')!
    expect(message.className).toContain('moderator-message')
    expect(within(message).getByRole('heading').textContent).toBe('Moderador')
    expect(within(message).getByText('Objeción')).toBeDefined()
    const chip = within(message).getByText('→ Partido Beta')
    expect(chip.getAttribute('style')).toContain('--party-color: #B3261E')
    // Never rendered as a party intervention.
    expect(within(message).queryByText(/Validación de citas/)).toBeNull()
    expect(
      screen.getAllByRole('article').filter((a) =>
        a.classList.contains('intervention'),
      ),
    ).toHaveLength(1)
  })

  it('addresses a message to everyone', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(
      moderatorMessage(1, { addressed_to: [], message_kind: 'question' }),
    )

    const message = screen
      .getByText('Concrete la cifra, por favor.')
      .closest('article')!
    expect(within(message).getByText('→ Todos')).toBeDefined()
    expect(within(message).getByText('Pregunta')).toBeDefined()
  })

  it('shows the status of a directed question on its message', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(moderatorMessage(1))
    socket.receive(questionUpdated(2, directedQuestion()))

    const message = () =>
      screen.getByText('Concrete la cifra, por favor.').closest('article')!
    expect(within(message()).getByText('Pendiente de respuesta')).toBeDefined()
    const controls = screen.getByRole('region', {
      name: 'Controles del moderador',
    })
    expect(within(controls).getByText('Preguntas pendientes: 1')).toBeDefined()

    socket.receive(
      completed(
        3,
        intervention('i-3', 'La cifra es 3.000 millones.', {
          speaker_id: 'p-beta',
          kind: 'reply',
          sequence: 3,
        }),
      ),
    )
    socket.receive(
      questionUpdated(
        4,
        directedQuestion({
          status: 'answered',
          response_intervention_id: 'i-3',
          resolved_at: '2026-11-17T10:03:00Z',
        }),
      ),
    )

    expect(within(message()).getByText('Respondida')).toBeDefined()
    expect(
      within(message())
        .getByRole('link', { name: 'Ver respuesta' })
        .getAttribute('href'),
    ).toBe('#intervention-i-3')
    expect(within(controls).queryByText(/Preguntas pendientes/)).toBeNull()
  })

  it('explains a cancelled or unanswerable question without codes', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(3, {
        debate: { ...detail().debate, status: 'running' },
        interventions: [
          intervention('m-1', 'Primera.', {
            speaker_id: 'moderator',
            kind: 'moderator',
            addressed_to: ['p-beta'],
          }),
          intervention('m-2', 'Segunda.', {
            speaker_id: 'moderator',
            kind: 'moderator',
            sequence: 1,
            addressed_to: ['p-alfa'],
          }),
        ],
        directed_questions: [
          directedQuestion({
            id: 1,
            status: 'cancelled',
            reason: 'debate_stopped',
          }),
          directedQuestion({
            id: 2,
            moderator_intervention_id: 'm-2',
            target_party: 'p-alfa',
            status: 'unanswerable',
            reason: 'no_turns_left',
          }),
        ],
      }),
    )

    const first = screen.getByText('Primera.').closest('article')!
    expect(within(first).getByText('Cancelada')).toBeDefined()
    expect(within(first).getByText(/el debate se detuvo/)).toBeDefined()
    const second = screen.getByText('Segunda.').closest('article')!
    expect(
      within(second).getByText(
        'Sin respuesta posible con los límites actuales del debate',
      ),
    ).toBeDefined()
    expect(document.body.textContent).not.toMatch(
      /debate_stopped|no_turns_left|unanswerable|cancelled/,
    )
  })

  it('shows why a directed question was refused and keeps the text', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))

    fireEvent.change(screen.getByLabelText('Destinatario'), {
      target: { value: 'p-alfa' },
    })
    const field = screen.getByLabelText(
      'Mensaje del moderador',
    ) as HTMLTextAreaElement
    fireEvent.change(field, { target: { value: '¿Y el coste?' } })
    fireEvent.click(button('Enviar mensaje'))
    const [message] = socket.sent as Record<string, unknown>[]
    socket.receive(
      rejected(
        String(message.command_id),
        'moderator_message',
        'question_unanswerable',
        'Partido Alfa ya no tiene turnos para responder.',
      ),
    )

    expect(screen.getByRole('alert').textContent).toMatch(
      'Partido Alfa ya no tiene turnos para responder.',
    )
    expect(document.body.textContent).not.toMatch('question_unanswerable')
    expect(field.value).toBe('¿Y el coste?')
  })

  it('renders historical correction syntax without raw markers', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(1, {
        interventions: [
          intervention(
            'i-1',
            'Me corrijo [RECTIFICO V-abc123], como en V-abc123.',
          ),
        ],
      }),
    )

    const card = screen.getByText(/Me corrijo/).closest('article')!
    expect(card.textContent).not.toMatch(/\[RECTIFICO/)
    expect(within(card).getByText('Rectificación V-abc123')).toBeDefined()
    expect(
      within(card).getByText('V-abc123', { selector: '.finding-ref' }),
    ).toBeDefined()
  })

  it('renders a topic change as a divider and updates the current topic', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(
      completed(
        1,
        intervention('t-1', 'Vivienda', {
          speaker_id: 'moderator',
          kind: 'topic_change',
          sequence: 1,
        }),
      ),
    )

    expect(screen.getByText('Nuevo tema: Vivienda').className).toContain(
      'topic-divider',
    )
    const bar = screen.getByRole('region', { name: 'Estado del debate' })
    expect(within(bar).getByText('Vivienda')).toBeDefined()
  })

  it('drops the live card of a turn cut by a moderator message', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(started(1, 'i-1'))
    socket.receive(token(2, 'i-1', 'Texto a medias'))
    const bar = screen.getByRole('region', { name: 'Estado del debate' })
    expect(within(bar).getByText('Interviene')).toBeDefined()

    socket.receive({
      type: 'intervention.cancelled',
      debate_id: DEBATE_ID,
      intervention_id: 'i-1',
      seq: 3,
      payload: { reason: 'moderator_message' },
    })
    socket.receive(moderatorMessage(4))

    expect(screen.queryByText('Texto a medias')).toBeNull()
    expect(screen.queryByText('Hablando…')).toBeNull()
    expect(within(bar).queryByText('Interviene')).toBeNull()
    expect(screen.getByText('Concrete la cifra, por favor.')).toBeDefined()
    expect(screen.getByText('En curso')).toBeDefined()
  })

  it('links a natural-language correction without altering the text', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(1, {
        debate: { ...detail().debate, status: 'running' },
        interventions: [
          intervention('i-2', 'Rectifico: el metro no es gratis.', {
            corrections: [
              { claim_id: 'c-1', ref: 'V-abc123', kind: 'corrected' },
            ],
          }),
        ],
      }),
    )

    expect(
      screen.getByText(
        (_, element) =>
          element?.classList.contains('content') === true &&
          element.textContent === 'Rectifico: el metro no es gratis.',
      ),
    ).toBeDefined()
    const chip = screen.getByRole('link', {
      name: 'Rectificación de V-abc123',
    })
    expect(chip.getAttribute('href')).toBe('#finding-c-1')
  })

  it('explains a budget pause and a resumable interruption', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(1, {
        debate: {
          ...detail().debate,
          status: 'paused',
          status_reason: 'budget_exhausted',
        },
      }),
    )
    expect(screen.getByText(/se ha alcanzado el presupuesto máximo/)).toBeDefined()

    socket.receive(statusEvent(2, 'interrupted', 'server_crash'))
    expect(screen.getByText(/Puedes reanudarlo/)).toBeDefined()
    socket.receive(
      statusEvent(3, 'interrupted', 'server_crash:checkpoint_mismatch'),
    )
    expect(screen.getByText(/no se puede reanudar/)).toBeDefined()
  })
})

describe('DebateContainer direct challenges', () => {
  it('loads pending replies over REST and follows live events', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url.endsWith('/challenges')
        ? new Response(JSON.stringify([challenge(1)]), { status: 200 })
        : new Response('[]', { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    await act(async () => {
      socket.receive(running(1))
    })
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/debates/${DEBATE_ID}/challenges`,
      undefined,
    )
    const region = screen.getByRole('region', { name: 'Réplicas pendientes' })
    expect(within(region).getAllByRole('listitem')).toHaveLength(1)

    act(() => {
      socket.receive(challengeEvent(2, challenge(2, { kind: 'question' })))
    })
    expect(within(region).getAllByRole('listitem')).toHaveLength(2)

    act(() => {
      socket.receive(
        challengeEvent(
          3,
          challenge(1, { status: 'expired', reason: 'expired' }),
        ),
      )
      socket.receive(
        challengeEvent(
          4,
          challenge(2, { kind: 'question', status: 'dropped' }),
        ),
      )
    })
    expect(
      screen.queryByRole('region', { name: 'Réplicas pendientes' }),
    ).toBeNull()
    // Diagnostics stay collapsed on the main screen.
    expect(
      screen.getByRole('button', { name: 'Diagnóstico' }).getAttribute(
        'aria-expanded',
      ),
    ).toBe('false')
  })

  it('heads the debate with its title and shows the question', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(
      snapshot(0, { debate: { ...detail().debate, title: 'Movilidad urbana' } }),
    )

    expect(
      screen.getByRole('heading', { level: 2, name: 'Movilidad urbana' }),
    ).toBeDefined()
    expect(
      screen.getByText('¿Debe ampliarse el transporte público?'),
    ).toBeDefined()
  })

  it.each(['stopped', 'paused', 'interrupted', 'awaiting_verification'] as const)(
    'never sends a command when it opens a %s debate',
    (status) => {
      render(<DebateContainer debateId={DEBATE_ID} />)
      const socket = latestSocket()
      socket.open()
      socket.receive(snapshot(0, { debate: { ...detail().debate, status } }))

      expect(socket.sent).toEqual([])
    },
  )

  it('waits for the moderator to start a debate when auto start is off', () => {
    render(<DebateContainer debateId={DEBATE_ID} autoStart={false} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(snapshot(0))
    socket.receive(snapshot(0))

    expect(socket.sent).toEqual([])

    const button = screen.getByRole('button', { name: 'Iniciar debate' })
    fireEvent.click(button)

    expect(socket.sent).toMatchObject([
      { type: 'start', expected_status: 'created' },
    ])
    expect((button as HTMLButtonElement).disabled).toBe(true)
  })

  it('offers no start button to a debate that starts on its own', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(snapshot(0))

    expect(screen.queryByRole('button', { name: 'Iniciar debate' })).toBeNull()
  })
})
