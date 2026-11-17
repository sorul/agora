import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  deleteDocument,
  getChunk,
  listDocuments,
  reindexDocument,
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
