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

  it('shows dates, version and source title, and unknown dates', async () => {
    mockFetch([
      document('doc-1', 'programa.pdf', {
        publication_date: '2023-05-10',
        effective_date: '2023-06-01',
        document_version: 'v2',
        source_title: 'Programa electoral',
      }),
      document('doc-2', 'nota.pdf', { publication_date: null }),
      // Historical payload without the Phase 3.1 fields.
      document('doc-3', 'viejo.pdf'),
    ])
    await renderLoaded()

    expect(row('programa.pdf').getByText('Publicación: 2023-05-10')).toBeDefined()
    expect(row('programa.pdf').getByText('Vigencia: 2023-06-01')).toBeDefined()
    expect(row('programa.pdf').getByText('Versión: v2')).toBeDefined()
    expect(
      row('programa.pdf').getByText('Fuente: Programa electoral'),
    ).toBeDefined()
    expect(row('nota.pdf').getByText('Fecha desconocida')).toBeDefined()
    expect(row('viejo.pdf').getByText('Fecha desconocida')).toBeDefined()
    expect(row('viejo.pdf').queryByText(/Versiones de esta fuente/)).toBeNull()
  })

  it('lists the versions of a source chronologically and warns on ambiguity', async () => {
    mockFetch([
      document('doc-1', 'programa-2023.pdf', {
        publication_date: '2023-05-10',
        document_version: 'v2',
        source_title: 'Programa',
        versions: [
          {
            document_id: 'doc-0',
            filename: 'programa-2019.pdf',
            publication_date: '2019-04-01',
            document_version: 'v1',
          },
          {
            document_id: 'doc-9',
            filename: 'borrador.pdf',
            publication_date: null,
            document_version: null,
          },
        ],
        version_ambiguity: true,
      }),
    ])
    await renderLoaded()

    expect(
      row('programa-2023.pdf').getByText(
        'Versiones de esta fuente: programa-2019.pdf (2019-04-01 · v1); ' +
          'este documento (2023-05-10 · v2); borrador.pdf (fecha desconocida)',
      ),
    ).toBeDefined()
    expect(
      row('programa-2023.pdf').getByText(/el orden no indica cuál es la correcta/),
    ).toBeDefined()
    expect(row('programa-2023.pdf').getByText(/Versiones ambiguas/)).toBeDefined()
  })

  it('uploads the optional dates and version', async () => {
    mockFetch([], {
      'POST /api/documents': () =>
        json(201, { action: 'created', document: programa }),
    })
    await renderLoaded()

    chooseFile('programa.pdf')
    fireEvent.change(screen.getByLabelText('Fecha de publicación'), {
      target: { value: '2023-05-10' },
    })
    fireEvent.change(screen.getByLabelText('Versión'), {
      target: { value: 'v2' },
    })
    fireEvent.change(screen.getByLabelText('Título de la fuente'), {
      target: { value: 'Programa electoral' },
    })
    upload()

    await screen.findByText('Documento indexado: programa.pdf')
    const [, init] = fetchMock.mock.calls.find(
      ([url, options]) =>
        url === '/api/documents' && options?.method === 'POST',
    )!
    const body = init.body as FormData
    expect(body.get('publication_date')).toBe('2023-05-10')
    expect(body.get('document_version')).toBe('v2')
    expect(body.get('source_title')).toBe('Programa electoral')
    expect(body.has('effective_date')).toBe(false)
    expect(screen.getByLabelText<HTMLInputElement>('Versión').value).toBe('')
  })

  it('edits the metadata in place, clearing an emptied field', async () => {
    const dated = document('doc-1', 'programa.pdf', {
      publication_date: '2023-05-10',
      document_version: 'v1',
    })
    let sent: unknown = null
    mockFetch([dated], {
      'PATCH /api/documents/doc-1/metadata': (init) => {
        sent = JSON.parse(String(init?.body))
        return json(200, {
          ...dated,
          publication_date: null,
          document_version: 'v2',
        })
      },
    })
    await renderLoaded()

    fireEvent.click(
      row('programa.pdf').getByRole('button', { name: 'Editar fechas y versión' }),
    )
    const form = within(
      screen.getByRole('form', { name: 'Fechas y versión de programa.pdf' }),
    )
    fireEvent.change(form.getByLabelText('Fecha de publicación'), {
      target: { value: '' },
    })
    fireEvent.change(form.getByLabelText('Versión'), {
      target: { value: 'v2' },
    })
    fireEvent.click(form.getByRole('button', { name: 'Guardar metadatos' }))

    expect(
      await screen.findByText('Metadatos actualizados: programa.pdf'),
    ).toBeDefined()
    expect(sent).toEqual({ publication_date: null, document_version: 'v2' })
    expect(row('programa.pdf').getByText('Fecha desconocida')).toBeDefined()
    expect(row('programa.pdf').getByText('Versión: v2')).toBeDefined()
    expect(screen.queryByRole('form')).toBeNull()
  })

  it('shows the 422 message next to its field', async () => {
    mockFetch([programa], {
      'PATCH /api/documents/doc-1/metadata': () =>
        json(422, {
          detail: [
            {
              loc: ['body', 'publication_date'],
              msg: 'La fecha debe tener el formato AAAA-MM-DD.',
              type: 'value_error',
            },
          ],
        }),
    })
    await renderLoaded()

    fireEvent.click(
      row('programa.pdf').getByRole('button', { name: 'Editar fechas y versión' }),
    )
    const form = within(screen.getByRole('form'))
    fireEvent.change(form.getByLabelText('Fecha de publicación'), {
      target: { value: '2023-02-28' },
    })
    fireEvent.click(form.getByRole('button', { name: 'Guardar metadatos' }))

    const message = await form.findByText(
      'La fecha debe tener el formato AAAA-MM-DD.',
    )
    expect(message.id).not.toBe('')
    const input = form.getByLabelText('Fecha de publicación')
    expect(input.getAttribute('aria-invalid')).toBe('true')
    expect(input.getAttribute('aria-describedby')).toBe(message.id)
  })

  it('reloads the list after editing a document with other versions', async () => {
    const withSibling = document('doc-1', 'a.pdf', {
      source_title: 'Programa',
      versions: [
        {
          document_id: 'doc-2',
          filename: 'b.pdf',
          publication_date: null,
          document_version: null,
        },
      ],
    })
    let listed = [withSibling, document('doc-2', 'b.pdf')]
    mockFetch([], {
      'GET /api/documents': () => json(200, listed),
      'PATCH /api/documents/doc-1/metadata': () => {
        const saved = { ...withSibling, source_title: null, versions: [] }
        listed = [saved, document('doc-2', 'b.pdf')]
        return json(200, saved)
      },
    })
    await renderLoaded()

    fireEvent.click(
      row('a.pdf').getByRole('button', { name: 'Editar fechas y versión' }),
    )
    const form = within(screen.getByRole('form'))
    fireEvent.change(form.getByLabelText('Título de la fuente'), {
      target: { value: '' },
    })
    fireEvent.click(form.getByRole('button', { name: 'Guardar metadatos' }))

    await screen.findByText('Metadatos actualizados: a.pdf')
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([url, init]) =>
          url === '/api/documents' && init === undefined,
        ),
      ).toHaveLength(2),
    )
    expect(row('a.pdf').queryByText(/Versiones de esta fuente/)).toBeNull()
  })
})
