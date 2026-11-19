import { afterEach, describe, expect, it, vi } from 'vitest'
import { models } from '../test/fixtures.ts'
import {
  ApiError,
  createDebate,
  deleteDocument,
  fetchModels,
  getChunk,
  listDocuments,
  reindexDocument,
  updateDocumentMetadata,
  uploadDocument,
} from './client.ts'

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubFetch(response: () => Response) {
  const fetchMock = vi.fn(async () => response())
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
})

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    if (error instanceof ApiError) return error
    throw error
  }
  throw new Error('expected a rejection')
}

describe('documents client', () => {
  it('lists the documents', async () => {
    const fetchMock = stubFetch(() => json(200, []))

    expect(await listDocuments()).toEqual([])
    expect(fetchMock).toHaveBeenCalledWith('/api/documents', undefined)
  })

  it('uploads a file as multipart form data without a manual content type', async () => {
    const fetchMock = stubFetch(() => json(201, { action: 'created' }))
    const file = new File(['hola'], 'programa.txt', { type: 'text/plain' })

    await uploadDocument(file, { partyId: 'p-alfa', sourceType: 'party_program' })

    const [url, init] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ]
    expect(url).toBe('/api/documents')
    expect(init.method).toBe('POST')
    expect(init.headers).toBeUndefined()
    const body = init.body as FormData
    expect(body).toBeInstanceOf(FormData)
    expect((body.get('file') as File).name).toBe('programa.txt')
    expect(body.get('party_id')).toBe('p-alfa')
    expect(body.get('source_type')).toBe('party_program')
  })

  it('omits the optional upload fields when not given', async () => {
    const fetchMock = stubFetch(() => json(201, { action: 'created' }))

    await uploadDocument(new File(['x'], 'nota.md'))

    const body = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1]
      .body as FormData
    expect(body.has('party_id')).toBe(false)
    expect(body.has('source_type')).toBe(false)
  })

  it('reindexes, deletes and loads a passage', async () => {
    const fetchMock = stubFetch(() => json(200, {}))

    await reindexDocument('doc-1', true)
    await getChunk('doc-1', 'doc-1:0002')
    fetchMock.mockImplementationOnce(
      async () => new Response(null, { status: 204 }),
    )
    await deleteDocument('doc-1')

    const calls = fetchMock.mock.calls as unknown as [string, RequestInit?][]
    expect(calls[0][0]).toBe('/api/documents/doc-1/reindex?force=true')
    expect(calls[0][1]?.method).toBe('POST')
    expect(calls[1][0]).toBe(
      '/api/documents/doc-1/chunks/' + encodeURIComponent('doc-1:0002'),
    )
    expect(calls[2][0]).toBe('/api/documents/doc-1')
    expect(calls[2][1]?.method).toBe('DELETE')
  })

  it('reads the message and duplicate id of a 409 object detail', async () => {
    stubFetch(() =>
      json(409, {
        detail: {
          msg: 'Este contenido ya está guardado como otro documento.',
          type: 'duplicate',
          duplicate_of: 'doc-abc',
        },
      }),
    )

    const error = await rejection(uploadDocument(new File(['x'], 'a.txt')))

    expect(error.status).toBe(409)
    expect(error.messages).toEqual([
      'Este contenido ya está guardado como otro documento.',
    ])
    expect(error.duplicateOf).toBe('doc-abc')
  })

  it.each([
    [413, 'El archivo supera el tamaño máximo permitido.'],
    [415, 'Formato de archivo no admitido.'],
  ])('reads the string detail of a %i response', async (status, message) => {
    stubFetch(() => json(status, { detail: message }))

    const error = await rejection(uploadDocument(new File(['x'], 'a.exe')))

    expect(error.status).toBe(status)
    expect(error.messages).toEqual([message])
    expect(error.duplicateOf).toBeNull()
  })
})

describe('document metadata client', () => {
  it('sends only the non-blank metadata fields of an upload', async () => {
    const fetchMock = stubFetch(() => json(201, { action: 'created' }))

    await uploadDocument(new File(['x'], 'programa.pdf'), {
      metadata: {
        publication_date: '2023-05-10',
        effective_date: '',
        document_version: ' v2 ',
        source_title: '   ',
      },
    })

    const body = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1]
      .body as FormData
    expect(body.get('publication_date')).toBe('2023-05-10')
    expect(body.get('document_version')).toBe('v2')
    expect(body.has('effective_date')).toBe(false)
    expect(body.has('source_title')).toBe(false)
  })

  it('patches the metadata as JSON, keeping explicit nulls', async () => {
    const fetchMock = stubFetch(() => json(200, { id: 'doc 1' }))

    await updateDocumentMetadata('doc 1', {
      publication_date: null,
      document_version: 'v3',
    })

    const [url, init] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ]
    expect(url).toBe('/api/documents/doc%201/metadata')
    expect(init.method).toBe('PATCH')
    expect(JSON.parse(init.body as string)).toEqual({
      publication_date: null,
      document_version: 'v3',
    })
  })

  it('maps 422 validation messages to their body field', async () => {
    stubFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'publication_date'],
            msg: 'Fecha no válida: usa el formato AAAA-MM-DD.',
            type: 'value_error',
          },
          { loc: ['query', 'x'], msg: 'Otro', type: 'value_error' },
        ],
      }),
    )

    const error = await rejection(
      updateDocumentMetadata('doc-1', { publication_date: '2023-13-01' }),
    )

    expect(error.fieldErrors).toEqual({
      publication_date: 'Fecha no válida: usa el formato AAAA-MM-DD.',
    })
    expect(error.messages).toContain(
      'Fecha no válida: usa el formato AAAA-MM-DD.',
    )
  })
})

describe('models client', () => {
  it('lists the models a debate may choose', async () => {
    const fetchMock = stubFetch(() => json(200, models))

    await expect(fetchModels()).resolves.toEqual(models)
    expect(fetchMock).toHaveBeenCalledWith('/api/models', undefined)
  })

  it('maps nested config errors to a dotted field', async () => {
    stubFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'config', 'model'],
            msg: 'El modelo seleccionado no está disponible.',
            type: 'value_error',
          },
        ],
      }),
    )

    const error = await rejection(
      createDebate({ question: '¿P?', party_ids: [], config: {} }),
    )

    expect(error.fieldErrors).toEqual({
      'config.model': 'El modelo seleccionado no está disponible.',
    })
  })
})
