import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  deleteDebate,
  duplicateDebate,
  exportDebate,
  historyQueryString,
  listDebates,
  renameDebate,
} from './client.ts'
import { formatDateTime, formatDuration } from './format.ts'

function json(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubFetch(response: () => Response) {
  const fetchMock = vi.fn(async () => response())
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function call(fetchMock: ReturnType<typeof stubFetch>, index = 0) {
  return fetchMock.mock.calls[index] as unknown as [string, RequestInit?]
}

async function rejection(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    if (error instanceof ApiError) return error
    throw error
  }
  throw new Error('expected a rejection')
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('history query string', () => {
  it('is empty without filters', () => {
    expect(historyQueryString({})).toBe('')
  })

  it('drops blank values', () => {
    expect(
      historyQueryString({ q: '   ', partyIds: [], statuses: [], createdFrom: '' }),
    ).toBe('')
  })

  it('carries every filter, sort and page, repeating lists', () => {
    expect(
      historyQueryString({
        q: ' transporte público ',
        partyIds: ['p-alfa', 'p-beta'],
        statuses: ['stopped', 'failed'],
        createdFrom: '2026-11-01',
        createdTo: '2026-11-30',
        sort: 'cost',
        order: 'asc',
        limit: 20,
        offset: 40,
      }),
    ).toBe(
      '?q=transporte+p%C3%BAblico&party_id=p-alfa&party_id=p-beta' +
        '&status=stopped&status=failed&created_from=2026-11-01' +
        '&created_to=2026-11-30&sort=cost&order=asc&limit=20&offset=40',
    )
  })

  it('keeps a zero offset', () => {
    expect(historyQueryString({ sort: 'duration', offset: 0 })).toBe(
      '?sort=duration&offset=0',
    )
  })
})

describe('history client', () => {
  it('lists debates with the query string', async () => {
    const page = { items: [], total: 0, limit: 20, offset: 0 }
    const fetchMock = stubFetch(() => json(200, page))

    expect(await listDebates({ q: 'agua', limit: 20 })).toEqual(page)
    expect(call(fetchMock)[0]).toBe('/api/debates?q=agua&limit=20')
  })

  it('renames a debate with a JSON body', async () => {
    const fetchMock = stubFetch(() => json(200, { id: 'd 1', title: 'Nuevo' }))

    await renameDebate('d 1', 'Nuevo')

    const [url, init] = call(fetchMock)
    expect(url).toBe('/api/debates/d%201')
    expect(init?.method).toBe('PATCH')
    expect(init?.body).toBe(JSON.stringify({ title: 'Nuevo' }))
  })

  it('reports the Spanish rename validation message by field', async () => {
    stubFetch(() =>
      json(422, {
        detail: [
          {
            loc: ['body', 'title'],
            msg: 'Value error, El título no puede estar vacío.',
          },
        ],
      }),
    )

    const error = await rejection(renameDebate('d1', ' '))
    expect(error.status).toBe(422)
    expect(error.fieldErrors.title).toMatch(/El título no puede estar vacío/)
  })

  it('deletes a debate with the explicit confirmation', async () => {
    const fetchMock = stubFetch(() => json(204, null))

    await deleteDebate('d1')

    const [url, init] = call(fetchMock)
    expect(url).toBe('/api/debates/d1?confirm=true')
    expect(init?.method).toBe('DELETE')
  })

  it('reports why a live debate cannot be deleted', async () => {
    stubFetch(() =>
      json(409, { detail: 'Detén el debate antes de eliminarlo.' }),
    )

    const error = await rejection(deleteDebate('d1'))
    expect(error.status).toBe(409)
    expect(error.messages).toEqual(['Detén el debate antes de eliminarlo.'])
  })

  it('duplicates a debate', async () => {
    const fetchMock = stubFetch(() => json(201, { id: 'd2' }))

    expect(await duplicateDebate('d1')).toEqual({ id: 'd2' })
    const [url, init] = call(fetchMock)
    expect(url).toBe('/api/debates/d1/duplicate')
    expect(init?.method).toBe('POST')
  })

  it('downloads an export with the server filename', async () => {
    const fetchMock = stubFetch(
      () =>
        new Response('# Debate', {
          status: 200,
          headers: {
            'Content-Type': 'text/markdown; charset=utf-8',
            'Content-Disposition': 'attachment; filename="debate-agua.md"',
          },
        }),
    )

    const file = await exportDebate('d1', 'markdown')

    expect(call(fetchMock)[0]).toBe('/api/debates/d1/export?format=markdown')
    expect(file.filename).toBe('debate-agua.md')
    expect(await file.blob.text()).toBe('# Debate')
  })

  it('falls back to a filename by id and format', async () => {
    stubFetch(() => new Response('{}', { status: 200 }))

    expect((await exportDebate('d1', 'json')).filename).toBe('debate-d1.json')
  })

  it('reports a debate that cannot be exported yet', async () => {
    stubFetch(() =>
      json(409, { detail: 'Solo se exportan debates terminados.' }),
    )

    const error = await rejection(exportDebate('d1', 'json'))
    expect(error.status).toBe(409)
    expect(error.messages).toEqual(['Solo se exportan debates terminados.'])
  })
})

describe('history formatting', () => {
  it('shows a dash for an unknown duration', () => {
    expect(formatDuration(null)).toBe('—')
  })

  it('formats seconds, minutes and hours', () => {
    expect(formatDuration(45)).toBe('45 s')
    expect(formatDuration(725)).toBe('12 min 5 s')
    expect(formatDuration(3720)).toBe('1 h 2 min')
  })

  it('formats a creation date in the Spanish locale', () => {
    expect(formatDateTime('2026-11-17T10:00:00Z')).toMatch(/^17\/11\/2026, \d{2}:\d{2}$/)
  })
})
