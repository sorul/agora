import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FakeWebSocket } from '../test/fakeWebSocket.ts'
import {
  DEBATE_ID,
  citation,
  completed,
  detail,
  finding,
  intervention,
  roundVerification,
  snapshot,
  started,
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

    expect(socket.sent).toEqual([{ type: 'start' }])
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

    expect(socket.sent).toEqual([{ type: 'stop' }])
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
    expect(second.sent).toEqual([{ type: 'stop' }])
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

    expect(first.sent).toEqual([{ type: 'start' }])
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
