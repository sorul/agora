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
    expect(screen.getByLabelText<HTMLInputElement>('Rondas').value).toBe('3')
    expect(
      screen.getByLabelText<HTMLInputElement>(
        'Máximo de intervenciones por ronda',
      ).value,
    ).toBe('10')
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

    fireEvent.click(screen.getByLabelText('Simulación'))
    fillQuestion('  ¿Transporte público gratuito?  ')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Gema Gamma/))
    fireEvent.change(screen.getByLabelText('Rondas'), {
      target: { value: '2' },
    })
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
        rounds: 2,
        max_interventions_per_round: 10,
        max_words_per_intervention: 300,
        max_cost_eur: '0.5',
        grounding_mode: 'simulation',
        model: 'fake/debate',
        pause_after_each_intervention: true,
      },
    })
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

  it('selects the documentary mode by default and lists it first', async () => {
    await renderLoaded()

    const radios = screen.getAllByRole<HTMLInputElement>('radio')
    expect(radios.map((radio) => radio.value)).toEqual([
      'documentary',
      'simulation',
    ])
    expect(radios.map((radio) => radio.checked)).toEqual([true, false])
    expect(screen.getByRole('note').textContent).toMatch(/^Modo documental/)
  })

  it('describes each mode and links it to its radio', async () => {
    await renderLoaded()

    const documentary = screen.getByLabelText('Documental')
    const simulation = screen.getByLabelText('Simulación')
    expect(documentary.getAttribute('aria-describedby')).toBe(
      'mode-documentary-help',
    )
    expect(simulation.getAttribute('aria-describedby')).toBe(
      'mode-simulation-help',
    )
    expect(document.getElementById('mode-documentary-help')?.textContent)
      .toMatch(/^Los portavoces se basan en los documentos subidos/)
    expect(document.getElementById('mode-simulation-help')?.textContent)
      .toMatch(/^Sin documentos: el modelo improvisa las posturas/)
  })

  it('shows the simulation notice when Simulación is chosen', async () => {
    await renderLoaded()

    fireEvent.click(screen.getByLabelText('Simulación'))

    expect(screen.getByRole('note').textContent).toMatch(/^Modo simulación/)
    expect(
      screen.getByLabelText<HTMLInputElement>('Simulación').checked,
    ).toBe(true)
  })

  it('sends the documentary mode and explains it', async () => {
    const onCreated = await renderLoaded()

    fireEvent.click(screen.getByLabelText('Documental'))

    expect(
      screen.getByText(
        'Las intervenciones se apoyan en los documentos locales indexados.',
      ),
    ).toBeDefined()
    expect(screen.getByRole('note').textContent).toMatch(/^Modo documental/)

    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    await waitFor(() => expect(onCreated).toHaveBeenCalled())
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) => url === '/api/debates' && options?.method === 'POST',
    )!
    expect(JSON.parse(init.body).config.grounding_mode).toBe('documentary')
    expect(JSON.parse(init.body).config.fact_check_enabled).toBe(true)
  })

  it('lets the moderator turn off fact-checking in documentary mode', async () => {
    const onCreated = await renderLoaded()

    fireEvent.click(screen.getByLabelText('Simulación'))
    expect(screen.queryByLabelText('Verificación de hechos')).toBeNull()
    fireEvent.click(screen.getByLabelText('Documental'))
    const toggle = screen.getByLabelText<HTMLInputElement>(
      'Verificación de hechos',
    )
    expect(toggle.checked).toBe(true)
    expect(screen.getByText(/^Solo en modo documental/)).toBeDefined()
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

  it('reports that no documents are indexed for the documentary mode', async () => {
    mockFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'config', 'grounding_mode'],
            msg: 'No hay documentos indexados para el modo documental.',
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
      'No hay documentos indexados para el modo documental. ' +
        'Sube y indexa al menos un documento en la sección de documentos, ' +
        'o elige el modo Simulación.',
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
