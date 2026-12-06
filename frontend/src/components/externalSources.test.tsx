import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type {
  ExternalCitation,
  ExternalSourceOut,
  VerificationExternalEvidence,
} from '../api/types.ts'
import { ExternalSourcesContainer } from '../containers/ExternalSourcesContainer.tsx'
import { initialDebateState } from '../debate/debateReducer.ts'
import { verificationViews } from '../debate/views.ts'
import {
  citation,
  defaults,
  detail,
  document,
  evidence,
  finding,
  parties,
  roundVerification,
} from '../test/fixtures.ts'
import { tokenizeContent } from '../ui/richText.ts'
import { DebateStatusBar } from './DebateStatusBar.tsx'
import { DocumentList } from './DocumentList.tsx'
import { ExternalSourceList } from './ExternalSourceList.tsx'
import { InterventionCard } from './InterventionCard.tsx'
import { RoundVerificationPanel } from './RoundVerificationPanel.tsx'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function external(
  marker: string,
  overrides: Partial<ExternalCitation> = {},
): ExternalCitation {
  return {
    marker,
    source_id: `ext-${marker}`,
    url: 'https://www.ine.es/epa',
    title: 'Encuesta de Población Activa',
    publisher: 'INE',
    published_date: '2026-10-24',
    retrieved_at: '2026-11-20T10:30:00Z',
    excerpt: 'El paro juvenil fue del 26,5 %.',
    source_kind: 'official_statistics',
    origin: 'external',
    ...overrides,
  }
}

function card(externalCitations: ExternalCitation[], content: string) {
  return render(
    <InterventionCard
      anchorId="intervention-i1"
      acronym="ALFA"
      partyName="Partido Alfa"
      color="#1e66f5"
      roundNumber={1}
      kind="opening"
      content={content}
      mentions={[]}
      citations={[citation('doc-1:0001')]}
      externalCitations={externalCitations}
    />,
  )
}

describe('external citations in an intervention', () => {
  it('lists them apart from the local citations', () => {
    card(
      [external('W1'), external('W2', { published_date: null, title: null })],
      'El paro juvenil es alto [W1] [F1].',
    )

    const local = screen.getByRole('list', { name: 'Fuentes citadas' })
    const block = screen.getByRole('region', {
      name: 'Fuentes externas (búsqueda web)',
    })
    expect(within(local).queryByText(/INE/)).toBeNull()
    const items = within(block).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    const link = within(items[0]).getByRole('link', {
      name: 'Encuesta de Población Activa',
    })
    expect(link.getAttribute('href')).toBe('https://www.ine.es/epa')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer nofollow')
    expect(items[0].textContent).toContain('INE')
    expect(items[0].textContent).toContain('Estadística oficial')
    expect(items[0].textContent).toContain('Publicado el 24/10/2026')
    expect(items[0].textContent).toMatch(/Consultado el 20\/11\/2026/)
    expect(items[0].textContent).toContain('El paro juvenil fue del 26,5 %.')
    // An untitled source shows its URL; a missing date is explicit.
    expect(
      within(items[1]).getByRole('link', { name: 'https://www.ine.es/epa' }),
    ).toBeTruthy()
    expect(items[1].textContent).toContain('Fecha no disponible')
  })

  it('renders the [Wn] markers of the text as links to the source', () => {
    card([external('W1')], 'Dato clave [W1] y otro [W7].')

    const marker = screen.getByRole('link', {
      name: 'Fuente externa W1: Encuesta de Población Activa (INE)',
    })
    expect(marker.textContent).toBe('W1')
    expect(marker.getAttribute('title')).toContain('INE')
    const target = marker.getAttribute('href')?.slice(1) ?? ''
    expect(target).not.toBe('')
    expect(globalThis.document.getElementById(target)?.textContent).toContain(
      'Encuesta de Población Activa',
    )
    // An unknown marker stays plain, never a link.
    expect(screen.queryByRole('link', { name: /W7/ })).toBeNull()
    expect(screen.getByText('[W7]')).toBeTruthy()
  })

  it('tokenizes [Wn] and [Fn] markers apart from the text', () => {
    expect(tokenizeContent('Dato [W12].', new Map())).toEqual([
      { kind: 'text', text: 'Dato ' },
      { kind: 'evidenceRefs', text: '[W12]', markers: ['W12'] },
      { kind: 'text', text: '.' },
    ])
    expect(tokenizeContent('Con [F01, W2] web', new Map())).toEqual([
      { kind: 'text', text: 'Con ' },
      { kind: 'evidenceRefs', text: '[F01, W2]', markers: ['F1', 'W2'] },
      { kind: 'text', text: ' web' },
    ])
  })

  it('shows no external block without external citations', () => {
    card([], 'Texto [F1].')
    expect(
      screen.queryByRole('region', { name: /Fuentes externas/ }),
    ).toBeNull()
  })
})

describe('external evidence in the verification panel', () => {
  function externalEvidence(
    marker: string,
    overrides: Partial<VerificationExternalEvidence> = {},
  ): VerificationExternalEvidence {
    return { ...external(marker), relation: 'supports', ...overrides }
  }

  function renderPanel(
    findingOverrides: Parameters<typeof finding>[1],
  ): HTMLElement {
    const [view] = verificationViews({
      ...initialDebateState,
      debate: {
        ...detail().debate,
        config: { ...defaults, fact_check_enabled: true },
      },
      participants: parties,
      verifications: [
        roundVerification(1, {
          status: 'completed',
          findings: [finding('c1', { status: 'supported', ...findingOverrides })],
        }),
      ],
    })
    const { container } = render(<RoundVerificationPanel view={view} />)
    for (const details of container.querySelectorAll('details')) {
      details.open = true
    }
    fireEvent.click(screen.getByRole('button', { name: /Ver evidencia/ }))
    return container
  }

  it('labels local and external evidence by origin', () => {
    renderPanel({
      evidence: [evidence('E1')],
      external_evidence: [externalEvidence('W1', { published_date: null })],
    })

    const list = screen.getByRole('list', { name: 'Evidencia' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0].textContent).toContain('Documento local')
    expect(items[0].textContent).not.toContain('Fuente externa')
    expect(items[1].textContent).toContain('Fuente externa')
    expect(items[1].textContent).toContain('INE')
    expect(items[1].textContent).toContain('Fecha no disponible')
    const link = within(items[1]).getByRole('link', {
      name: 'Encuesta de Población Activa',
    })
    expect(link.getAttribute('rel')).toBe('noopener noreferrer nofollow')
  })

  it('shows the external_only flag', () => {
    renderPanel({
      evidence: [],
      external_evidence: [externalEvidence('W1')],
      flags: ['external_only'],
    })

    expect(screen.getByText('Basado solo en fuentes externas')).toBeTruthy()
  })
})

describe('web search indicator', () => {
  it('says whether web search is on for the debate', () => {
    const { rerender } = render(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={1}
        costs={null}
        webSearch
      />,
    )
    expect(screen.getByText('Búsqueda web: activada')).toBeTruthy()

    rerender(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={1}
        costs={null}
        webSearch={false}
      />,
    )
    expect(screen.getByText('Búsqueda web: desactivada')).toBeTruthy()
  })
})

describe('documents list', () => {
  it('marks documents promoted from a web search', () => {
    render(
      <DocumentList
        documents={[
          document('doc-1', 'programa.pdf'),
          document('doc-2', 'web-abc-ext-1.md', {
            format: 'markdown',
            origin: 'web',
            origin_url: 'https://www.ine.es/epa',
          }),
        ]}
        parties={parties}
        activity={{}}
        locked={false}
        onReindex={() => {}}
        onDelete={() => {}}
      />,
    )

    const web = within(screen.getByRole('listitem', { name: 'web-abc-ext-1.md' }))
    const local = within(screen.getByRole('listitem', { name: 'programa.pdf' }))
    expect(web.getByText('Origen: búsqueda web')).toBeTruthy()
    expect(local.queryByText('Origen: búsqueda web')).toBeNull()
  })
})

describe('promoting an external source to the local corpus', () => {
  const SOURCES_URL = '/api/debates/debate-1/external-sources'
  const PROMOTE_URL = `${SOURCES_URL}/ext-1/promote`

  function source(overrides: Partial<ExternalSourceOut> = {}): ExternalSourceOut {
    return {
      source_id: 'ext-1',
      url: 'https://www.ine.es/epa',
      title: 'Encuesta de Población Activa',
      publisher: 'INE',
      published_date: null,
      retrieved_at: '2026-11-20T10:30:00Z',
      excerpt: 'El paro juvenil fue del 26,5 %.',
      source_kind: 'official_statistics',
      promoted: false,
      document_id: null,
      ...overrides,
    }
  }

  function json(status: number, body: unknown): Response {
    return new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
  }

  function mockFetch(promote: () => Response) {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${url}`
      if (key === `GET ${SOURCES_URL}`) return json(200, [source()])
      if (key === `POST ${PROMOTE_URL}`) return promote()
      return json(404, { detail: 'No encontrado' })
    })
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  function posts(fetchMock: ReturnType<typeof vi.fn>) {
    return fetchMock.mock.calls.filter(
      ([, init]) => (init as RequestInit | undefined)?.method === 'POST',
    )
  }

  async function openDialog() {
    render(
      <ExternalSourcesContainer
        debateId="debate-1"
        participants={parties}
        refreshKey={null}
      />,
    )
    const button = await screen.findByRole('button', {
      name: 'Añadir al corpus local',
    })
    fireEvent.click(button)
    return screen.getByRole('dialog')
  }

  it('cancelling the confirmation sends nothing', async () => {
    const fetchMock = mockFetch(() => json(201, {}))

    const dialog = await openDialog()
    expect(dialog.textContent).toMatch(/no descarga la página/)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancelar' }))

    expect(screen.queryByRole('dialog')).toBeNull()
    expect(posts(fetchMock)).toEqual([])
  })

  it('confirming sends the explicit request with the chosen party', async () => {
    const fetchMock = mockFetch(() =>
      json(201, {
        action: 'created',
        document: document('doc-9', 'web.md', { origin: 'web' }),
      }),
    )

    const dialog = await openDialog()
    fireEvent.change(within(dialog).getByLabelText('Partido (opcional)'), {
      target: { value: 'p-alfa' },
    })
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Añadir al corpus' }),
    )

    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
    const [url, init] = posts(fetchMock)[0] as [string, RequestInit]
    expect(url).toBe(PROMOTE_URL)
    expect(JSON.parse(String(init.body))).toEqual({
      confirm: true,
      party_id: 'p-alfa',
    })
    expect(await screen.findByText('Añadida al corpus local')).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(
      screen.queryByRole('button', { name: 'Añadir al corpus local' }),
    ).toBeNull()
  })

  it('shows a 409 as already in the corpus', async () => {
    mockFetch(() =>
      json(409, {
        detail: {
          msg: 'Esta fuente externa ya está en el corpus local.',
          type: 'already_promoted',
          document_id: 'doc-9',
        },
      }),
    )

    const dialog = await openDialog()
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Añadir al corpus' }),
    )

    expect(
      await screen.findByText('Esta fuente externa ya está en el corpus local.'),
    ).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('keeps the dialog open with the error on failure', async () => {
    mockFetch(() => json(503, { detail: 'Índice no disponible.' }))

    const dialog = await openDialog()
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Añadir al corpus' }),
    )

    expect(await within(dialog).findByRole('alert')).toBeTruthy()
    expect(within(dialog).getByRole('alert').textContent).toBe(
      'Índice no disponible.',
    )
  })
})

describe('the debate external sources block', () => {
  function source(
    id: string,
    title: string,
    retrievedBy: string[],
    citedBy: string[] = [],
  ): ExternalSourceOut {
    return {
      source_id: id,
      url: `https://example.org/${id}`,
      title,
      publisher: 'example.org',
      published_date: null,
      retrieved_at: '2026-11-20T10:30:00Z',
      excerpt: 'Extracto.',
      source_kind: 'unknown',
      promoted: false,
      document_id: null,
      retrieved_by: retrievedBy,
      cited_by: citedBy,
    }
  }

  function renderList(sources: ExternalSourceOut[]) {
    return render(
      <ExternalSourceList
        sources={sources}
        participants={parties}
        notes={{}}
        busy={false}
        onPromote={() => {}}
      />,
    )
  }

  function groupTitles(view: ReturnType<typeof render>) {
    return Array.from(view.container.querySelectorAll('h4')).map(
      (h) => h.textContent,
    )
  }

  it('starts folded, with the source count in its summary', () => {
    const view = renderList([
      source('a', 'Fuente A', ['p-alfa']),
      source('b', 'Fuente B', ['p-beta']),
    ])

    const details = view.container.querySelector('details')
    expect(details).not.toBeNull()
    expect(details?.open).toBe(false)
    expect(details?.querySelector('summary')?.textContent).toBe(
      'Fuentes externas del debate (2)',
    )
  })

  it('groups the sources by the party that searched, in debate order', () => {
    const view = renderList([
      source('b', 'Fuente B', ['p-beta']),
      source('a', 'Fuente A', ['p-alfa']),
      source('v', 'Fuente V', ['fact_checker']),
      source('x', 'Fuente X', []),
    ])

    expect(groupTitles(view)).toEqual([
      'Partido Alfa (1)',
      'Partido Beta (1)',
      'Verificador independiente (1)',
      'Sin atribuir (1)',
    ])
    const alfa = screen.getByRole('region', { name: 'Partido Alfa' })
    expect(within(alfa).getByText('Fuente A')).toBeTruthy()
    expect(within(alfa).queryByText('Fuente B')).toBeNull()
  })

  it('lists a source under every party that found it', () => {
    renderList([source('a', 'Fuente A', ['p-alfa', 'p-beta'])])

    for (const name of ['Partido Alfa', 'Partido Beta']) {
      const group = screen.getByRole('region', { name })
      expect(within(group).getByText('Fuente A')).toBeTruthy()
    }
  })

  it('marks the sources the party cited in its interventions', () => {
    renderList([
      source('a', 'Fuente A', ['p-alfa', 'p-beta'], ['p-beta']),
    ])

    const alfa = screen.getByRole('region', { name: 'Partido Alfa' })
    const beta = screen.getByRole('region', { name: 'Partido Beta' })
    expect(within(alfa).queryByText('Citada en sus intervenciones')).toBeNull()
    expect(within(beta).getByText('Citada en sus intervenciones')).toBeTruthy()
  })
})
