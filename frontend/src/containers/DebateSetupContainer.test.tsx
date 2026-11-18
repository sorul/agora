import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { debateDefaults, detail, parties } from '../test/fixtures.ts'
import { DebateSetupContainer } from './DebateSetupContainer.tsx'

type Responder = (init?: RequestInit) => Response

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let fetchMock: ReturnType<typeof vi.fn>

function mockFetch(post: Responder) {
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/parties') return json(200, parties)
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

  it('shows the simulation notice by default', async () => {
    await renderLoaded()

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

    fireEvent.click(screen.getByLabelText('Documental'))
    fillQuestion('¿Pregunta?')
    fireEvent.click(screen.getByLabelText(/Ana Alfa/))
    fireEvent.click(screen.getByLabelText(/Bruno Beta/))
    submit()

    expect(
      await screen.findByText(
        'No hay documentos indexados para el modo documental.',
      ),
    ).toBeDefined()
    expect(onCreated).not.toHaveBeenCalled()
  })
})
