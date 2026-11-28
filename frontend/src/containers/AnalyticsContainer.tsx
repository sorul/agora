import { useEffect, useState } from 'react'
import {
  ApiError,
  getAnalytics,
  getDebateAnalytics,
  listDebates,
  listParties,
} from '../api/client.ts'
import type {
  DebateAnalytics,
  DebateHistoryEntry,
  GlobalAnalytics,
  Party,
} from '../api/types.ts'
import {
  DebateAnalyticsView,
  GlobalAnalyticsView,
} from '../components/AnalyticsViews.tsx'

interface AnalyticsContainerProps {
  // Debate shown first (e.g. the active one); the user may pick another.
  initialDebateId?: string | null
}

type Overview =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | {
      kind: 'ready'
      analytics: GlobalAnalytics
      parties: Party[]
      debates: DebateHistoryEntry[]
    }

type DebateLoad =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | { kind: 'ready'; data: DebateAnalytics }

// The latest debates the selector lists (the listing's upper bound).
const DEBATE_LIMIT = 100

function messageOf(error: unknown): string {
  return error instanceof ApiError
    ? error.messages.join(' ')
    : 'respuesta inesperada del servidor.'
}

function hasUsage(data: unknown): boolean {
  const usage = (data as { usage?: unknown } | null)?.usage
  return typeof usage === 'object' && usage !== null
}

// Usage and cost analytics from persisted records only: loading it
// never calls a language model.
export function AnalyticsContainer({
  initialDebateId = null,
}: AnalyticsContainerProps) {
  const [overview, setOverview] = useState<Overview>({ kind: 'loading' })
  const [selected, setSelected] = useState(initialDebateId ?? '')
  const [debate, setDebate] = useState<DebateLoad>({ kind: 'loading' })

  useEffect(() => {
    let active = true
    Promise.all([
      getAnalytics(),
      listParties(),
      listDebates({ limit: DEBATE_LIMIT }),
    ]).then(
      ([analytics, parties, page]) => {
        if (!active) return
        setOverview(
          hasUsage(analytics)
            ? { kind: 'ready', analytics, parties, debates: page.items ?? [] }
            : { kind: 'failed', message: messageOf(null) },
        )
      },
      (error: unknown) => {
        if (active) setOverview({ kind: 'failed', message: messageOf(error) })
      },
    )
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    if (selected === '') return
    let active = true
    getDebateAnalytics(selected).then(
      (data) => {
        if (!active) return
        setDebate(
          hasUsage(data)
            ? { kind: 'ready', data }
            : { kind: 'failed', message: messageOf(null) },
        )
      },
      (error: unknown) => {
        if (active) setDebate({ kind: 'failed', message: messageOf(error) })
      },
    )
    return () => {
      active = false
    }
  }, [selected])

  const select = (id: string) => {
    setDebate({ kind: 'loading' })
    setSelected(id)
  }

  return (
    <section className="analytics-page" aria-labelledby="analytics-title">
      <h2 id="analytics-title">Analítica</h2>
      <p className="hint">
        Uso y costes calculados a partir de los registros guardados. Consultar
        la analítica no genera llamadas al modelo de lenguaje.
      </p>
      {overview.kind === 'loading' && (
        <p role="status">Cargando analítica…</p>
      )}
      {overview.kind === 'failed' && (
        <p className="alert alert-error" role="alert">
          {`No se pudo cargar la analítica: ${overview.message}`}
        </p>
      )}
      {overview.kind === 'ready' && (
        <>
          <GlobalAnalyticsView data={overview.analytics} />
          <DebateSection
            debates={overview.debates}
            parties={overview.parties}
            selected={selected}
            onSelect={select}
            load={debate}
          />
        </>
      )}
    </section>
  )
}

interface DebateSectionProps {
  debates: DebateHistoryEntry[]
  parties: Party[]
  selected: string
  onSelect: (id: string) => void
  load: DebateLoad
}

function DebateSection({
  debates,
  parties,
  selected,
  onSelect,
  load,
}: DebateSectionProps) {
  if (debates.length === 0 && selected === '') {
    return <p className="hint">Todavía no hay debates que analizar.</p>
  }
  const known = debates.some((entry) => entry.id === selected)
  const entry = debates.find((item) => item.id === selected)
  return (
    <div className="analytics-debate">
      <div className="field">
        <label htmlFor="analytics-debate">Debate</label>
        <select
          id="analytics-debate"
          value={selected}
          onChange={(e) => onSelect(e.target.value)}
        >
          <option value="">Elige un debate…</option>
          {selected !== '' && !known && (
            <option value={selected}>Debate seleccionado</option>
          )}
          {debates.map((item) => (
            <option key={item.id} value={item.id}>
              {item.title}
            </option>
          ))}
        </select>
      </div>
      {selected !== '' && load.kind === 'loading' && (
        <p role="status">Cargando la analítica del debate…</p>
      )}
      {selected !== '' && load.kind === 'failed' && (
        <p className="alert alert-error" role="alert">
          {`No se pudo cargar la analítica del debate: ${load.message}`}
        </p>
      )}
      {selected !== '' && load.kind === 'ready' && (
        <DebateAnalyticsView
          data={load.data}
          parties={parties}
          partyOrder={entry?.party_ids ?? load.data.by_party.map((p) => p.party_id)}
        />
      )}
    </div>
  )
}
