import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.tsx'
import { FakeWebSocket } from './test/fakeWebSocket.ts'
import {
  debateDefaults,
  detail,
  document as indexedDocument,
  historyEntry,
  historyPage,
  models,
  parties,
  snapshot,
} from './test/fixtures.ts'

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

// The catalog, the documents, the history and debate creation.
function stubApi(page = historyPage([historyEntry()])) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    if (url === '/api/parties') return json(200, parties)
    if (url === '/api/models') return json(200, models)
    if (url === '/api/debates/defaults') return json(200, debateDefaults)
    if (url === '/api/documents') return json(200, [indexedDocument('doc-1', 'programa.pdf')])
    if (url === '/api/debates' && method === 'POST') {
      return json(201, detail().debate)
    }
    if (url.endsWith('/duplicate')) {
      return json(201, { ...detail().debate, id: 'debate-2' })
    }
    if (url.startsWith('/api/debates?')) return json(200, page)
    return json(200, [])
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function nav() {
  return screen.getByRole('navigation', { name: 'Secciones' })
}

function tab(name: string) {
  return within(nav()).getByRole('button', { name })
}

beforeEach(() => {
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
  // The setup view loads the catalog; keep it pending for these checks.
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function createDebate() {
  fireEvent.change(await screen.findByLabelText('Pregunta del debate'), {
    target: { value: '¿Debe ampliarse el transporte público?' },
  })
  fireEvent.click(screen.getByRole('checkbox', { name: /Partido Alfa/ }))
  fireEvent.click(screen.getByRole('checkbox', { name: /Partido Beta/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Crear debate' }))
  await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))
}

describe('App', () => {
  it('shows the Spanish product heading and subtitle', () => {
    render(<App />)

    expect(
      screen.getByRole('heading', { level: 1, name: 'Ágora' }),
    ).toBeDefined()
    expect(
      screen.getByText('Plataforma de debates políticos multiagente'),
    ).toBeDefined()
  })

  it('shows the simulated-statements notice on the setup screen', async () => {
    stubApi()
    render(<App />)

    expect((await screen.findByRole('note')).textContent).toMatch(
      /^Portavoces simulados: sus intervenciones no son posiciones oficiales/,
    )
  })

  it('navigates between the six sections, marking the current one', () => {
    render(<App />)

    expect(
      within(nav())
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual([
      'Nuevo debate',
      'Debate activo',
      'Historial',
      'Documentos',
      'Analítica',
      'Configuración',
    ])
    expect(tab('Nuevo debate').getAttribute('aria-current')).toBe('page')
    expect((tab('Debate activo') as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(tab('Documentos'))
    expect(screen.getByText('Cargando documentos…')).toBeDefined()
    expect(tab('Documentos').getAttribute('aria-current')).toBe('page')
    expect(tab('Nuevo debate').getAttribute('aria-current')).toBeNull()

    fireEvent.click(tab('Historial'))
    expect(screen.queryByText('Cargando documentos…')).toBeNull()
    expect(screen.getByText('Cargando historial…')).toBeDefined()

    fireEvent.click(tab('Analítica'))
    expect(screen.getByRole('heading', { name: 'Analítica' })).toBeDefined()

    fireEvent.click(tab('Configuración'))
    expect(screen.getByRole('heading', { name: 'Configuración' })).toBeDefined()
  })

  it('creates a debate from the setup and starts it in the active view', async () => {
    stubApi()
    render(<App />)

    await createDebate()
    const socket = FakeWebSocket.latest()
    socket.open()
    socket.receive(snapshot(0))

    expect(tab('Debate activo').getAttribute('aria-current')).toBe('page')
    expect(
      screen.getByRole('heading', { name: 'Debate 17/11/2026 10:00' }),
    ).toBeDefined()
    expect(socket.sent).toMatchObject([{ type: 'start' }])
  })

  it('keeps the active debate mounted while switching sections', async () => {
    stubApi()
    render(<App />)

    await createDebate()
    const socket = FakeWebSocket.latest()
    socket.open()
    socket.receive(snapshot(0))

    fireEvent.click(tab('Documentos'))
    fireEvent.click(tab('Historial'))

    expect(socket.closedByClient).toBe(false)
    expect(FakeWebSocket.instances).toHaveLength(1)
    expect(
      screen.queryByRole('heading', { name: 'Debate 17/11/2026 10:00' }),
    ).toBeNull()

    fireEvent.click(tab('Debate activo'))

    expect(
      screen.getByRole('heading', { name: 'Debate 17/11/2026 10:00' }),
    ).toBeDefined()
    expect(FakeWebSocket.instances).toHaveLength(1)
  })

  it.each(['stopped', 'paused', 'interrupted', 'created'] as const)(
    'opens a %s debate from the history without starting or resuming it',
    async (status) => {
      stubApi(historyPage([historyEntry({ status })]))
      render(<App />)

      fireEvent.click(tab('Historial'))
      const article = await screen.findByRole('article', {
        name: 'Movilidad urbana',
      })
      fireEvent.click(within(article).getByRole('button', { name: 'Abrir' }))

      expect(tab('Debate activo').getAttribute('aria-current')).toBe('page')
      const socket = FakeWebSocket.latest()
      socket.open()
      socket.receive(
        snapshot(0, { debate: { ...detail().debate, status } }),
      )
      socket.receive(
        snapshot(0, { debate: { ...detail().debate, status } }),
      )

      expect(socket.sent).toEqual([])
    },
  )

  it('opens a duplicated debate ready to start on demand', async () => {
    stubApi()
    render(<App />)

    fireEvent.click(tab('Historial'))
    const article = await screen.findByRole('article', {
      name: 'Movilidad urbana',
    })
    fireEvent.click(
      within(article).getByRole('button', { name: 'Duplicar configuración' }),
    )

    await waitFor(() =>
      expect(tab('Debate activo').getAttribute('aria-current')).toBe('page'),
    )
    const socket = FakeWebSocket.latest()
    expect(socket.url).toMatch(/\/ws\/debates\/debate-2$/)
    socket.open()
    socket.receive(
      snapshot(0, { debate: { ...detail().debate, id: 'debate-2' } }),
    )
    expect(socket.sent).toEqual([])

    fireEvent.click(screen.getByRole('button', { name: 'Iniciar debate' }))

    expect(socket.sent).toMatchObject([
      { type: 'start', expected_status: 'created' },
    ])
  })
})
