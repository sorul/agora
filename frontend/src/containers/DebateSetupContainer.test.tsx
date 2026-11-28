import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  debateDefaults,
  detail,
  models,
  parties,
} from '../test/fixtures.ts'
import { DebateSetupContainer } from './DebateSetupContainer.tsx'

type Responder = (init?: RequestInit) => Response

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let fetchMock: ReturnType<typeof vi.fn>

function mockFetch(
  post: Responder,
  modelsResponse: () => Response = () => json(200, models),
) {
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/parties') return json(200, parties)
    if (url === '/api/models') return modelsResponse()
    if (url === '/api/debates/defaults') return json(200, debateDefaults)
    if (url === '/api/debates' && init?.method === 'POST') return post(init)
    return json(404, { detail: 'No encontrado' })
  })
  vi.stubGlobal('fetch', fetchMock)
}

beforeEach(() => mockFetch(() => json(201, detail().debate)))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

async function renderLoaded(onCreated = vi.fn()) {
  render(<DebateSetupContainer onCreated={onCreated} />)
  await screen.findByLabelText(/Ana Alfa/)
  return onCreated
}

function fillQuestion(text: string) {
  fireEvent.change(screen.getByLabelText('Pregunta del debate'), {
    target: { value: text },
  })
}

const WORDS = 'Máximo de palabras por intervención'

function chooseModel(id: string) {
  fireEvent.change(screen.getByLabelText('Modelo'), {
    target: { value: id },
  })
}

function submit() {
  fireEvent.click(screen.getByRole('button', { name: 'Crear debate' }))
}

describe('DebateSetupContainer', () => {
  it('renders the parties and the server defaults', async () => {
    await renderLoaded()

    expect(screen.getByLabelText(/Bruno Beta/)).toBeDefined()
    expect(screen.getByText('@PGA')).toBeDefined()
    // The moderator ends rounds: no round or turn limits to set.
    expect(screen.queryByLabelText('Rondas')).toBeNull()
    expect(
      screen.queryByLabelText('Máximo de intervenciones por ronda'),
    ).toBeNull()
    expect(
      screen.getByLabelText<HTMLInputElement>(
        'Máximo de palabras por intervención',
      ).value,
    ).toBe('300')
    expect(
      screen.getByLabelText<HTMLInputElement>('Presupuesto máximo (€)').value,
    ).toBe('1')
  })

  it('requires a question and at least two parties', async () => {
    await renderLoaded()

    submit()

    expect(screen.getByText('Escribe la pregunta del debate.')).toBeDefined()
    expect(screen.getByText('Selecciona al menos dos partidos.')).toBeDefined()

    fillQuestion('¿Transporte público gratuito?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    submit()

    expect(screen.getByText('Selecciona al menos dos partidos.')).toBeDefined()
    expect(fetchMock).not.toHaveBeenCalledWith(
      '/api/debates',
      expect.anything(),
    )
  })

  it('posts the question, parties and limits, then reports the id', async () => {
    const onCreated = await renderLoaded()

    fillQuestion('  ¿Transporte público gratuito?  ')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Gema Gamma/))
    fireEvent.change(screen.getByLabelText('Presupuesto máximo (€)'), {
      target: { value: '0,5' },
    })
    submit()

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith('debate-1'))
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) => url === '/api/debates' && options?.method === 'POST',
    )!
    expect(JSON.parse(init.body)).toEqual({
      question: '¿Transporte público gratuito?',
      party_ids: ['p-alfa', 'p-gamma'],
      config: {
        max_words_per_intervention: 300,
        max_cost_eur: '0.5',
        model: 'fake/debate',
        pause_after_each_intervention: true,
        fact_check_enabled: true,
        memory_recent_interventions: 10,
        memory_summary_enabled: true,
        parallel_openings: true,
        web_search_enabled: false,
      },
    })
  })

  it('disables web search, with why, when no provider is configured', async () => {
    await renderLoaded()
    const toggle = screen.getByLabelText<HTMLInputElement>(
      /Búsqueda web externa/,
    )
    expect(toggle.disabled).toBe(true)
    expect(toggle.checked).toBe(false)
    expect(screen.getByText(/no hay ningún proveedor de búsqueda configurado/))
      .toBeDefined()
  })

  it('offers web search when available and sends the memory and opening choices', async () => {
    mockFetch(() => json(201, detail().debate))
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === '/api/parties') return json(200, parties)
      if (url === '/api/models') return json(200, models)
      if (url === '/api/debates/defaults') {
        return json(200, {
          ...debateDefaults,
          memory_summary_enabled: true,
          parallel_openings: true,
          web_search_available: true,
        })
      }
      if (url === '/api/debates' && init?.method === 'POST') {
        return json(201, detail().debate)
      }
      return json(404, { detail: 'No encontrado' })
    })
    const onCreated = await renderLoaded()
    const search = screen.getByLabelText<HTMLInputElement>(
      /Búsqueda web externa/,
    )
    expect(search.disabled).toBe(false)
    expect(screen.getByText(/fuentes externas no son de confianza/))
      .toBeDefined()

    fireEvent.click(search)
    fireEvent.click(screen.getByLabelText(/Resúmenes de memoria/))
    fireEvent.click(screen.getByLabelText(/Aperturas en paralelo/))
    fireEvent.change(
      screen.getByLabelText('Intervenciones recientes en memoria'),
      { target: { value: '6' } },
    )
    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) => url === '/api/debates' && options?.method === 'POST',
    )!
    expect(JSON.parse(init.body).config).toMatchObject({
      web_search_enabled: true,
      memory_summary_enabled: false,
      parallel_openings: false,
      memory_recent_interventions: 6,
    })
  })

  it('rejects a recent-memory window below one before posting', async () => {
    await renderLoaded()
    fireEvent.change(
      screen.getByLabelText('Intervenciones recientes en memoria'),
      { target: { value: '0' } },
    )
    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    expect(
      screen.getByText('La memoria reciente debe incluir al menos 1 intervención.'),
    ).toBeDefined()
    expect(fetchMock).not.toHaveBeenCalledWith('/api/debates', expect.anything())
  })

  it('shows the validation messages returned by the server', async () => {
    mockFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'party_ids'],
            msg: 'Partido desconocido: p-x',
            type: 'value_error',
          },
        ],
      }),
    )
    const onCreated = await renderLoaded()

    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    expect(await screen.findByText('Partido desconocido: p-x')).toBeDefined()
    expect(onCreated).not.toHaveBeenCalled()
  })

  it('offers no debate mode: every debate is documentary', async () => {
    await renderLoaded()

    expect(screen.queryAllByRole('radio')).toEqual([])
    expect(screen.queryByText(/simulación/i)).toBeNull()
    expect(
      screen.getByText(
        'Las intervenciones se apoyan en los documentos locales indexados.',
      ),
    ).toBeDefined()
    expect(screen.getByRole('note').textContent).toMatch(
      /^Portavoces simulados: sus intervenciones no son posiciones oficiales/,
    )
  })

  it('lets the moderator turn off fact-checking', async () => {
    const onCreated = await renderLoaded()

    const toggle = screen.getByLabelText<HTMLInputElement>(
      'Verificación de hechos',
    )
    expect(toggle.checked).toBe(true)
    expect(screen.getByText(/^Tras cada ronda, un verificador/)).toBeDefined()
    expect(screen.getByRole('note').textContent).toMatch(
      /verificador independiente/,
    )

    fireEvent.click(toggle)
    expect(screen.getByRole('note').textContent).toMatch(
      /No se ha realizado una verificación independiente/,
    )
    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) => url === '/api/debates' && options?.method === 'POST',
    )!
    expect(JSON.parse(init.body).config.fact_check_enabled).toBe(false)
    expect(JSON.parse(init.body).config).not.toHaveProperty('grounding_mode')
  })

  it.each([
    [false, true],
    [true, false],
  ])('posts the auto-pause choice (unchecked: %s)', async (uncheck, sent) => {
    const onCreated = await renderLoaded()
    const toggle = screen.getByLabelText<HTMLInputElement>(
      /Pausar automáticamente tras cada intervención/,
    )
    // Checked by default.
    expect(toggle.checked).toBe(true)
    if (uncheck) {
      fireEvent.click(toggle)
      expect(toggle.checked).toBe(false)
    }

    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) => url === '/api/debates' && options?.method === 'POST',
    )!
    expect(JSON.parse(init.body).config.pause_after_each_intervention).toBe(
      sent,
    )
  })

  it('reports that no documents are indexed', async () => {
    mockFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'config'],
            msg:
              'No hay documentos indexados: sube al menos un documento ' +
              'para crear un debate.',
            type: 'value_error',
          },
        ],
      }),
    )
    const onCreated = await renderLoaded()

    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe(
      'No hay documentos indexados: sube al menos un documento para crear ' +
        'un debate. Ve a la sección de documentos para subir e indexar uno.',
    )
    expect(onCreated).not.toHaveBeenCalled()
  })
  it('lists the models and selects the server default', async () => {
    await renderLoaded()

    const select = screen.getByLabelText<HTMLSelectElement>('Modelo')
    expect(select.value).toBe('fake/debate')
    expect(
      Array.from(select.options).map((option) => option.textContent),
    ).toEqual(['Simulado (sin coste)', 'Gemini Flash (recomendado)'])
    expect(
      screen.getByText('Precio por 1000 tokens: precio no disponible.'),
    ).toBeDefined()
    const words = screen.getByLabelText<HTMLInputElement>(WORDS)
    expect(words.min).toBe('20')
    expect(words.max).toBe('2000')
  })

  it('applies the range of the chosen model to the words', async () => {
    await renderLoaded()
    const words = screen.getByLabelText<HTMLInputElement>(WORDS)

    chooseModel('gemini/gemini-flash-latest')

    expect(words.min).toBe('60')
    expect(words.max).toBe('400')
    // 300 fits 60–400, so the moderator's value is kept.
    expect(words.value).toBe('300')
    expect(
      screen.getByText(
        'Precio por 1000 tokens: entrada 0,00028 €, salida 0,0023 €. ' +
          'Con razonamiento.',
      ),
    ).toBeDefined()

    chooseModel('fake/debate')
    fireEvent.change(words, { target: { value: '1500' } })
    chooseModel('gemini/gemini-flash-latest')

    expect(words.value).toBe('200')
  })

  it('rejects words outside the model range before posting', async () => {
    await renderLoaded()

    chooseModel('gemini/gemini-flash-latest')
    fireEvent.change(screen.getByLabelText(WORDS), {
      target: { value: '500' },
    })
    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    expect(
      screen.getByText(
        'Con Gemini Flash (recomendado), las palabras por intervención ' +
          'deben estar entre 60 y 400.',
      ),
    ).toBeDefined()
    expect(fetchMock).not.toHaveBeenCalledWith(
      '/api/debates',
      expect.anything(),
    )
  })

  it('posts the chosen model', async () => {
    const onCreated = await renderLoaded()

    chooseModel('gemini/gemini-flash-latest')
    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) => url === '/api/debates' && options?.method === 'POST',
    )!
    const { config } = JSON.parse(init.body)
    expect(config.model).toBe('gemini/gemini-flash-latest')
    expect(config.max_words_per_intervention).toBe(300)
  })

  it('shows server errors on the model and words next to them', async () => {
    mockFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'config', 'model'],
            msg: 'El modelo seleccionado no está disponible.',
            type: 'value_error',
          },
          {
            loc: ['body', 'config', 'max_words_per_intervention'],
            msg:
              'Con Simulado (sin coste), las palabras por intervención ' +
              'deben estar entre 20 y 2000.',
            type: 'value_error',
          },
        ],
      }),
    )
    const onCreated = await renderLoaded()

    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    const modelError = await screen.findByText(
      'El modelo seleccionado no está disponible.',
    )
    expect(modelError.id).toBe('model-error')
    expect(
      screen.getByLabelText('Modelo').getAttribute('aria-describedby'),
    ).toContain('model-error')
    const wordsError = screen.getByText(/^Con Simulado \(sin coste\)/)
    expect(wordsError.id).toBe('maxWords-error')
    // Shown once, next to its field, not repeated in the general list.
    expect(screen.queryByRole('alert')).toBeNull()
    expect(onCreated).not.toHaveBeenCalled()
  })

  it('reports a failure to load the models instead of the form', async () => {
    mockFetch(
      () => json(201, detail().debate),
      () => json(500, { detail: 'No se pudieron cargar los modelos.' }),
    )
    render(<DebateSetupContainer onCreated={vi.fn()} />)

    expect(
      (await screen.findByRole('alert')).textContent,
    ).toBe('No se pudieron cargar los modelos.')
    expect(screen.queryByRole('button', { name: 'Crear debate' })).toBeNull()
  })

  it('refuses to show the form when no model is available', async () => {
    mockFetch(
      () => json(201, detail().debate),
      () => json(200, []),
    )
    render(<DebateSetupContainer onCreated={vi.fn()} />)

    expect((await screen.findByRole('alert')).textContent).toBe(
      'No hay modelos disponibles para crear un debate.',
    )
  })
})
