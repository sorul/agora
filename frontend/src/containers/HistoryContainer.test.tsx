import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DebateHistoryPage } from '../api/types.ts'
import {
  detail,
  historyEntry,
  historyPage,
  models,
  parties,
} from '../test/fixtures.ts'
import { HistoryContainer } from './HistoryContainer.tsx'

function json(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

type Handler = (
  url: string,
  init: RequestInit | undefined,
) => Response | Promise<Response> | undefined

// Parties and models from the fixtures; everything else from `handler`,
// the history listing defaulting to `page`.
function stubApi(page: DebateHistoryPage, handler: Handler = () => undefined) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const handled = await handler(url, init)
    if (handled !== undefined) return handled
    if (url === '/api/parties') return json(200, parties)
    if (url === '/api/models') return json(200, models)
    if (url.startsWith('/api/debates') && (init?.method ?? 'GET') === 'GET') {
      return json(200, page)
    }
    return json(500, { detail: `unexpected ${url}` })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function urls(fetchMock: ReturnType<typeof stubApi>): string[] {
  return fetchMock.mock.calls.map((args) => (args as unknown[])[0] as string)
}

function historyUrls(fetchMock: ReturnType<typeof stubApi>): string[] {
  return fetchMock.mock.calls
    .map((args) => args as unknown as [string, RequestInit | undefined])
    .filter(
      ([url, init]) =>
        url.startsWith('/api/debates') && (init?.method ?? 'GET') === 'GET',
    )
    .map(([url]) => url)
}

function calls(fetchMock: ReturnType<typeof stubApi>, method: string) {
  return fetchMock.mock.calls
    .map((args) => args as unknown as [string, RequestInit | undefined])
    .filter(([, init]) => init?.method === method)
}

const noop = () => {}

function renderHistory(
  props: Partial<Parameters<typeof HistoryContainer>[0]> = {},
) {
  return render(
    <HistoryContainer
      onOpen={noop}
      onDuplicated={noop}
      onDeleted={noop}
      {...props}
    />,
  )
}

async function entry(title = 'Movilidad urbana') {
  return screen.findByRole('article', { name: title })
}

beforeEach(() => {
  vi.stubGlobal('URL', Object.assign(URL, {
    createObjectURL: vi.fn(() => 'blob:export'),
    revokeObjectURL: vi.fn(),
  }))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('HistoryContainer', () => {
  it('shows a loading state while the history loads', () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
    renderHistory()

    expect(screen.getByRole('status').textContent).toBe('Cargando historial…')
  })

  it('shows an empty state when there are no debates', async () => {
    stubApi(historyPage([]))
    renderHistory()

    expect(await screen.findByText('Todavía no hay debates.')).toBeDefined()
  })

  it('shows an error with a retry when the history fails', async () => {
    let fail = true
    const fetchMock = stubApi(historyPage([historyEntry()]), (url) =>
      url.startsWith('/api/debates') && fail
        ? json(500, { detail: 'Base de datos no disponible.' })
        : undefined,
    )
    renderHistory()

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('Base de datos no disponible.')

    fail = false
    fireEvent.click(within(alert).getByRole('button', { name: 'Reintentar' }))

    expect(await entry()).toBeDefined()
    expect(historyUrls(fetchMock)).toHaveLength(2)
  })

  it('lists every field of a debate entry', async () => {
    stubApi(historyPage([historyEntry()]))
    renderHistory()

    const article = await entry()
    const field = (term: string) =>
      within(article).getByText(term).nextElementSibling?.textContent

    expect(
      within(article).getByRole('heading', { level: 3 }).textContent,
    ).toBe('Movilidad urbana')
    expect(
      within(article).getByText('¿Debe ampliarse el transporte público?'),
    ).toBeDefined()
    const badges = within(article).getAllByText(/^Partido (Alfa|Beta)$/)
    expect(badges.map((badge) => badge.textContent)).toEqual([
      'Partido Alfa',
      'Partido Beta',
    ])
    expect(badges[0].getAttribute('style')).toContain('--party-color: #2F6FB0')
    expect(field('Creado')).toMatch(/^17\/11\/2026, \d{2}:\d{2}$/)
    expect(field('Estado')).toBe('Detenido')
    expect(field('Rondas completadas')).toBe('3')
    expect(field('Intervenciones')).toBe('7')
    expect(field('Coste acumulado')).toBe('0,0123 €')
    expect(field('Duración')).toBe('12 min 5 s')
    expect(field('Modelo')).toBe('Gemini Flash (recomendado)')
    expect(within(article).queryByText(/simulaci/i)).toBeNull()
  })

  it('shows a dash for a debate whose duration is unknown', async () => {
    stubApi(
      historyPage([historyEntry({ duration_seconds: null, status: 'running' })]),
    )
    renderHistory()

    const article = await entry()
    expect(
      within(article).getByText('Duración').nextElementSibling?.textContent,
    ).toBe('—')
    expect(
      within(article).getByText('Estado').nextElementSibling?.textContent,
    ).toBe('En curso')
  })

  it('requests the first page sorted by date by default', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]))
    renderHistory()
    await entry()

    expect(historyUrls(fetchMock)).toEqual([
      '/api/debates?sort=created_at&order=desc&limit=20&offset=0',
    ])
  })

  it('applies search, party, status, date and sort filters', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]))
    renderHistory()
    await entry()

    const form = screen.getByRole('search', { name: 'Filtros del historial' })
    fireEvent.change(
      within(form).getByLabelText('Buscar por título o tema'),
      { target: { value: 'transporte' } },
    )
    fireEvent.click(within(form).getByRole('checkbox', { name: /Partido Alfa/ }))
    fireEvent.click(within(form).getByRole('checkbox', { name: /Partido Beta/ }))
    fireEvent.change(within(form).getByLabelText('Estado'), {
      target: { value: 'stopped' },
    })
    fireEvent.change(within(form).getByLabelText('Creado desde'), {
      target: { value: '2026-11-01' },
    })
    fireEvent.change(within(form).getByLabelText('Creado hasta'), {
      target: { value: '2026-11-30' },
    })
    fireEvent.change(within(form).getByLabelText('Ordenar por'), {
      target: { value: 'cost' },
    })
    fireEvent.change(within(form).getByLabelText('Orden'), {
      target: { value: 'asc' },
    })
    fireEvent.click(within(form).getByRole('button', { name: 'Aplicar filtros' }))

    await waitFor(() => expect(historyUrls(fetchMock)).toHaveLength(2))
    expect(historyUrls(fetchMock)[1]).toBe(
      '/api/debates?q=transporte&party_id=p-alfa&party_id=p-beta' +
        '&status=stopped&created_from=2026-11-01&created_to=2026-11-30' +
        '&sort=cost&order=asc&limit=20&offset=0',
    )
  })

  it('sorts by duration and clears the filters', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]))
    renderHistory()
    await entry()

    const form = screen.getByRole('search', { name: 'Filtros del historial' })
    fireEvent.change(within(form).getByLabelText('Ordenar por'), {
      target: { value: 'duration' },
    })
    fireEvent.click(within(form).getByRole('button', { name: 'Aplicar filtros' }))
    await waitFor(() => expect(historyUrls(fetchMock)).toHaveLength(2))
    expect(historyUrls(fetchMock)[1]).toBe(
      '/api/debates?sort=duration&order=desc&limit=20&offset=0',
    )

    fireEvent.click(within(form).getByRole('button', { name: 'Limpiar filtros' }))
    await waitFor(() => expect(historyUrls(fetchMock)).toHaveLength(3))
    expect(historyUrls(fetchMock)[2]).toBe(
      '/api/debates?sort=created_at&order=desc&limit=20&offset=0',
    )
  })

  it('says no debate matches when filters leave nothing', async () => {
    stubApi(historyPage([]))
    renderHistory()
    await screen.findByText('Todavía no hay debates.')

    fireEvent.change(screen.getByLabelText('Buscar por título o tema'), {
      target: { value: 'nada' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar filtros' }))

    expect(
      await screen.findByText('Ningún debate coincide con los filtros.'),
    ).toBeDefined()
  })

  it('pages through the history with the total', async () => {
    const fetchMock = stubApi(
      historyPage([historyEntry()], { total: 45 }),
      (url) =>
        url.includes('offset=20')
          ? json(200, historyPage([historyEntry()], { total: 45, offset: 20 }))
          : undefined,
    )
    renderHistory()
    await entry()

    const pager = screen.getByRole('navigation', {
      name: 'Paginación del historial',
    })
    expect(pager.textContent).toContain('Página 1 de 3 · 45 debates')
    const previous = within(pager).getByRole('button', { name: 'Anterior' })
    expect((previous as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(within(pager).getByRole('button', { name: 'Siguiente' }))

    await waitFor(() =>
      expect(pager.textContent).toContain('Página 2 de 3 · 45 debates'),
    )
    expect(historyUrls(fetchMock)[1]).toBe(
      '/api/debates?sort=created_at&order=desc&limit=20&offset=20',
    )
  })

  it('opens a debate', async () => {
    stubApi(historyPage([historyEntry()]))
    const onOpen = vi.fn()
    renderHistory({ onOpen })

    fireEvent.click(
      within(await entry()).getByRole('button', { name: 'Abrir' }),
    )

    expect(onOpen).toHaveBeenCalledWith('debate-1')
  })

  it('renames a debate inline', async () => {
    let title = 'Movilidad urbana'
    const fetchMock = stubApi(historyPage([historyEntry()]), (url, init) => {
      if (init?.method === 'PATCH') {
        title = (JSON.parse(String(init.body)) as { title: string }).title
        return json(200, { ...detail().debate, title })
      }
      if (url.startsWith('/api/debates')) {
        return json(200, historyPage([historyEntry({ title })]))
      }
      return undefined
    })
    renderHistory()

    const article = await entry()
    fireEvent.click(within(article).getByRole('button', { name: 'Renombrar' }))
    fireEvent.change(within(article).getByLabelText('Nuevo título'), {
      target: { value: 'Transporte 2026' },
    })
    fireEvent.click(within(article).getByRole('button', { name: 'Guardar' }))

    expect(await entry('Transporte 2026')).toBeDefined()
    const [[url, init]] = calls(fetchMock, 'PATCH')
    expect(url).toBe('/api/debates/debate-1')
    expect(init?.body).toBe(JSON.stringify({ title: 'Transporte 2026' }))
  })

  it('shows the validation message of a rejected rename', async () => {
    stubApi(historyPage([historyEntry()]), (_url, init) =>
      init?.method === 'PATCH'
        ? json(422, {
            detail: [
              {
                loc: ['body', 'title'],
                msg: 'Value error, El título no puede estar vacío.',
              },
            ],
          })
        : undefined,
    )
    renderHistory()

    const article = await entry()
    fireEvent.click(within(article).getByRole('button', { name: 'Renombrar' }))
    fireEvent.change(within(article).getByLabelText('Nuevo título'), {
      target: { value: '' },
    })
    fireEvent.click(within(article).getByRole('button', { name: 'Guardar' }))

    expect((await within(article).findByRole('alert')).textContent).toBe(
      'El título no puede estar vacío.',
    )
    expect(within(article).getByLabelText('Nuevo título')).toBeDefined()
  })

  it('cancels a rename without a request', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]))
    renderHistory()

    const article = await entry()
    fireEvent.click(within(article).getByRole('button', { name: 'Renombrar' }))
    fireEvent.click(within(article).getByRole('button', { name: 'Cancelar' }))

    expect(within(article).queryByLabelText('Nuevo título')).toBeNull()
    expect(calls(fetchMock, 'PATCH')).toHaveLength(0)
  })

  it('asks for confirmation before deleting and cancels without a request', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]))
    renderHistory()

    const trigger = within(await entry()).getByRole('button', {
      name: 'Eliminar',
    })
    // A real click focuses the button; jsdom's synthetic one does not.
    trigger.focus()
    fireEvent.click(trigger)

    const dialog = screen.getByRole('dialog', { name: '¿Eliminar el debate?' })
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    expect(dialog.textContent).toContain('Movilidad urbana')
    const cancel = within(dialog).getByRole('button', { name: 'Cancelar' })
    expect(document.activeElement).toBe(cancel)

    fireEvent.click(cancel)

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
    expect(calls(fetchMock, 'DELETE')).toHaveLength(0)
  })

  it('cancels the delete confirmation with Escape', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]))
    renderHistory()

    fireEvent.click(
      within(await entry()).getByRole('button', { name: 'Eliminar' }),
    )
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls(fetchMock, 'DELETE')).toHaveLength(0)
  })

  it('deletes a debate once confirmed and reloads the history', async () => {
    let deleted = false
    const fetchMock = stubApi(historyPage([historyEntry()]), (url, init) => {
      if (init?.method === 'DELETE') {
        deleted = true
        return json(204, null)
      }
      if (url.startsWith('/api/debates') && deleted) {
        return json(200, historyPage([]))
      }
      return undefined
    })
    const onDeleted = vi.fn()
    renderHistory({ onDeleted })

    fireEvent.click(
      within(await entry()).getByRole('button', { name: 'Eliminar' }),
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Eliminar definitivamente' }),
    )

    expect(await screen.findByText('Todavía no hay debates.')).toBeDefined()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls(fetchMock, 'DELETE').map(([url]) => url)).toEqual([
      '/api/debates/debate-1?confirm=true',
    ])
    expect(onDeleted).toHaveBeenCalledWith('debate-1')
  })

  it('shows why a debate must be stopped before deleting it', async () => {
    stubApi(historyPage([historyEntry({ status: 'paused' })]), (_url, init) =>
      init?.method === 'DELETE'
        ? json(409, {
            detail:
              'No se puede eliminar un debate en curso: detenlo primero.',
          })
        : undefined,
    )
    const onDeleted = vi.fn()
    renderHistory({ onDeleted })

    fireEvent.click(
      within(await entry()).getByRole('button', { name: 'Eliminar' }),
    )
    fireEvent.click(
      screen.getByRole('button', { name: 'Eliminar definitivamente' }),
    )

    const dialog = screen.getByRole('dialog')
    expect((await within(dialog).findByRole('alert')).textContent).toBe(
      'No se puede eliminar un debate en curso: detenlo primero.',
    )
    expect(onDeleted).not.toHaveBeenCalled()
  })

  it('duplicates a configuration and opens the new debate', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]), (_url, init) =>
      init?.method === 'POST'
        ? json(201, { ...detail().debate, id: 'debate-2' })
        : undefined,
    )
    const onDuplicated = vi.fn()
    renderHistory({ onDuplicated })

    fireEvent.click(
      within(await entry()).getByRole('button', {
        name: 'Duplicar configuración',
      }),
    )

    await waitFor(() => expect(onDuplicated).toHaveBeenCalledWith('debate-2'))
    expect(calls(fetchMock, 'POST').map(([url]) => url)).toEqual([
      '/api/debates/debate-1/duplicate',
    ])
  })

  it('shows why a configuration cannot be duplicated', async () => {
    stubApi(historyPage([historyEntry()]), (_url, init) =>
      init?.method === 'POST'
        ? json(422, {
            detail: [
              {
                loc: ['body', 'config'],
                msg: 'Value error, No hay ningún documento indexado.',
              },
            ],
          })
        : undefined,
    )
    const onDuplicated = vi.fn()
    renderHistory({ onDuplicated })

    const article = await entry()
    fireEvent.click(
      within(article).getByRole('button', { name: 'Duplicar configuración' }),
    )

    expect((await within(article).findByRole('alert')).textContent).toBe(
      'No hay ningún documento indexado.',
    )
    expect(onDuplicated).not.toHaveBeenCalled()
  })

  it('offers exports only for ended debates', async () => {
    stubApi(
      historyPage([
        historyEntry(),
        historyEntry({ id: 'debate-2', title: 'En marcha', status: 'running' }),
      ]),
    )
    renderHistory()

    expect(
      within(await entry()).getByRole('button', { name: 'Exportar Markdown' }),
    ).toBeDefined()
    expect(
      within(await entry('En marcha')).queryByRole('button', {
        name: /Exportar/,
      }),
    ).toBeNull()
  })

  it('downloads an export with the server filename', async () => {
    const fetchMock = stubApi(historyPage([historyEntry()]), (url) =>
      url.includes('/export')
        ? new Response('{"schema_version": 1}', {
            status: 200,
            headers: {
              'Content-Type': 'application/json',
              'Content-Disposition': 'attachment; filename="movilidad-urbana.json"',
            },
          })
        : undefined,
    )
    const downloads: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(
      function (this: HTMLAnchorElement) {
        downloads.push(`${this.download} ${this.href}`)
      },
    )
    renderHistory()

    fireEvent.click(
      within(await entry()).getByRole('button', { name: 'Exportar JSON' }),
    )

    await waitFor(() =>
      expect(downloads).toEqual(['movilidad-urbana.json blob:export']),
    )
    expect(urls(fetchMock)).toContain(
      '/api/debates/debate-1/export?format=json',
    )
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:export')
  })

  it('shows why a debate cannot be exported', async () => {
    stubApi(historyPage([historyEntry()]), (url) =>
      url.includes('/export')
        ? json(409, { detail: 'Solo se exportan debates terminados.' })
        : undefined,
    )
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => {})
    renderHistory()

    const article = await entry()
    fireEvent.click(
      within(article).getByRole('button', { name: 'Exportar Markdown' }),
    )

    expect((await within(article).findByRole('alert')).textContent).toBe(
      'Solo se exportan debates terminados.',
    )
    expect(click).not.toHaveBeenCalled()
  })
})
