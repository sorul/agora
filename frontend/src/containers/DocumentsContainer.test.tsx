import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut } from '../api/types.ts'
import { document, parties } from '../test/fixtures.ts'
import { DocumentsContainer } from './DocumentsContainer.tsx'

type Handler = (init?: RequestInit) => Response

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let fetchMock: ReturnType<typeof vi.fn>

function mockFetch(
  documents: DocumentOut[],
  routes: Record<string, Handler> = {},
) {
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${url}`
    if (key in routes) return routes[key](init)
    if (key === 'GET /api/parties') return json(200, parties)
    if (key === 'GET /api/documents') return json(200, documents)
    return json(404, { detail: 'No encontrado' })
  })
  vi.stubGlobal('fetch', fetchMock)
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const programa = document('doc-1', 'programa.pdf', {
  party_id: 'p-alfa',
  source_type: 'party_program',
})

async function renderLoaded() {
  render(<DocumentsContainer />)
  await waitFor(() =>
    expect(screen.queryByText('Cargando documentos…')).toBeNull(),
  )
}

function row(filename: string) {
  return within(screen.getByRole('listitem', { name: filename }))
}

function chooseFile(name: string) {
  const file = new File(['contenido'], name)
  fireEvent.change(screen.getByLabelText('Archivo'), {
    target: { files: [file] },
  })
  return file
}

function upload() {
  fireEvent.click(screen.getByRole('button', { name: 'Subir documento' }))
}

describe('DocumentsContainer', () => {
  beforeEach(() => mockFetch([]))

  it('lists documents with party, format, status and counts', async () => {
    mockFetch([
      programa,
      document('doc-2', 'escaneado.pdf', {
        status: 'failed',
        error_code: 'scanned',
        error_message: 'El PDF no tiene texto extraíble (no se aplica OCR).',
        page_count: null,
        chunk_count: 0,
      }),
      document('doc-3', 'notas.md', {
        format: 'markdown',
        status: 'stale',
        stale: true,
        page_count: null,
      }),
    ])
    await renderLoaded()

    expect(row('programa.pdf').getByText('Partido Alfa')).toBeDefined()
    expect(row('programa.pdf').getByText('PDF')).toBeDefined()
    expect(row('programa.pdf').getByText('Programa del partido')).toBeDefined()
    expect(row('programa.pdf').getByText('Indexado')).toBeDefined()
    expect(row('programa.pdf').getByText('3 páginas · 7 fragmentos')).toBeDefined()
    expect(row('escaneado.pdf').getByText('Error')).toBeDefined()
    expect(
      row('escaneado.pdf').getByText(
        'El PDF no tiene texto extraíble (no se aplica OCR).',
      ),
    ).toBeDefined()
    expect(row('notas.md').getByText('Sin partido')).toBeDefined()
    expect(
      row('notas.md').getByText('Desactualizado — requiere reindexar'),
    ).toBeDefined()
    expect(row('notas.md').getByText('7 fragmentos')).toBeDefined()
  })

  it('shows an empty state', async () => {
    await renderLoaded()

    expect(screen.getByText('Todavía no hay documentos.')).toBeDefined()
  })

  it('uploads a file with party and source type and lists it', async () => {
    mockFetch([], {
      'POST /api/documents': () =>
        json(201, { action: 'created', document: programa }),
    })
    await renderLoaded()

    chooseFile('programa.pdf')
    fireEvent.change(screen.getByLabelText('Partido'), {
      target: { value: 'p-alfa' },
    })
    expect(
      screen.getByLabelText<HTMLSelectElement>('Tipo de documento').value,
    ).toBe('party_program')
    upload()

    expect(
      await screen.findByText('Documento indexado: programa.pdf'),
    ).toBeDefined()
    expect(row('programa.pdf').getByText('Indexado')).toBeDefined()
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) =>
        url === '/api/documents' && options?.method === 'POST',
    )!
    const body = init.body as FormData
    expect((body.get('file') as File).name).toBe('programa.pdf')
    expect(body.get('party_id')).toBe('p-alfa')
    expect(body.get('source_type')).toBe('party_program')
  })

  it('requires a file before uploading', async () => {
    await renderLoaded()

    upload()

    expect(screen.getByText('Selecciona un archivo.')).toBeDefined()
  })

  it('reports an unchanged upload', async () => {
    mockFetch([programa], {
      'POST /api/documents': () =>
        json(200, { action: 'unchanged', document: programa }),
    })
    await renderLoaded()

    chooseFile('programa.pdf')
    upload()

    expect(
      await screen.findByText(
        'Sin cambios: el documento ya estaba indexado: programa.pdf',
      ),
    ).toBeDefined()
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
  })

  it('reports a failed ingestion with the backend message', async () => {
    const failed = document('doc-9', 'vacio.txt', {
      format: 'txt',
      status: 'failed',
      error_code: 'empty',
      error_message: 'El documento no contiene texto.',
      page_count: null,
      chunk_count: 0,
    })
    mockFetch([], {
      'POST /api/documents': () =>
        json(200, { action: 'failed', document: failed }),
    })
    await renderLoaded()

    chooseFile('vacio.txt')
    upload()

    expect((await screen.findByRole('alert')).textContent).toBe(
      'No se pudo indexar el documento: vacio.txt. ' +
        'El documento no contiene texto.',
    )
    expect(row('vacio.txt').getByText('Error')).toBeDefined()
  })

  it('names the existing document of a duplicate upload', async () => {
    mockFetch([programa], {
      'POST /api/documents': () =>
        json(409, {
          detail: {
            msg: 'Este contenido ya está guardado como otro documento.',
            type: 'duplicate',
            duplicate_of: 'doc-1',
          },
        }),
    })
    await renderLoaded()

    chooseFile('copia.pdf')
    upload()

    expect((await screen.findByRole('alert')).textContent).toBe(
      'Este contenido ya está guardado como «programa.pdf».',
    )
  })

  it.each([
    [413, 'El archivo supera el tamaño máximo permitido.'],
    [415, 'Formato de archivo no admitido.'],
    [503, 'El índice local no está disponible.'],
  ])('shows the %i upload error', async (status, message) => {
    mockFetch([], {
      'POST /api/documents': () => json(status, { detail: message }),
    })
    await renderLoaded()

    chooseFile('grande.pdf')
    upload()

    expect((await screen.findByRole('alert')).textContent).toBe(message)
  })

  it('reindexes a stale document', async () => {
    const stale = { ...programa, status: 'stale' as const, stale: true }
    mockFetch([stale], {
      'POST /api/documents/doc-1/reindex?force=false': () =>
        json(200, { action: 'updated', document: programa }),
    })
    await renderLoaded()

    fireEvent.click(row('programa.pdf').getByRole('button', { name: 'Reindexar' }))

    expect(
      await screen.findByText('Documento actualizado: programa.pdf'),
    ).toBeDefined()
    expect(row('programa.pdf').getByText('Indexado')).toBeDefined()
  })

  it('deletes a document after confirmation', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    mockFetch([programa], {
      'DELETE /api/documents/doc-1': () => new Response(null, { status: 204 }),
    })
    await renderLoaded()

    fireEvent.click(row('programa.pdf').getByRole('button', { name: 'Eliminar' }))

    expect(
      await screen.findByText('Documento eliminado: programa.pdf'),
    ).toBeDefined()
    expect(confirm).toHaveBeenCalledWith(
      '¿Eliminar «programa.pdf»? Se borrará del índice local.',
    )
    expect(screen.queryByRole('listitem', { name: 'programa.pdf' })).toBeNull()
  })

  it('keeps the document when the deletion is not confirmed', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    mockFetch([programa])
    await renderLoaded()

    fireEvent.click(row('programa.pdf').getByRole('button', { name: 'Eliminar' }))

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE'),
      ).toBe(false),
    )
    expect(screen.getByRole('listitem', { name: 'programa.pdf' })).toBeDefined()
  })

  it('disables the row actions while a request is in flight', async () => {
    mockFetch([programa], {
      'POST /api/documents/doc-1/reindex?force=false': () =>
        new Promise<Response>(() => {}) as unknown as Response,
    })
    await renderLoaded()

    fireEvent.click(row('programa.pdf').getByRole('button', { name: 'Reindexar' }))

    const busy = await row('programa.pdf').findByRole('button', {
      name: 'Reindexando…',
    })
    expect(busy).toHaveProperty('disabled', true)
    expect(
      row('programa.pdf').getByRole('button', { name: 'Eliminar' }),
    ).toHaveProperty('disabled', true)
  })
})
