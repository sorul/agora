import type { FormEvent } from 'react'
import { formatDateTime, formatDuration, formatEur } from '../api/format.ts'
import type {
  DebateHistoryEntry,
  ExportFormat,
  ModelProfile,
  Party,
} from '../api/types.ts'
import { isTerminal } from '../debate/controls.ts'
import { STATUS_LABELS } from '../debate/labels.ts'
import { modelLabel } from '../debate/models.ts'
import { NEUTRAL_PARTY_COLOR } from '../ui/partyColor.ts'
import { PartyBadge } from './PartyBadge.tsx'

// The entry being renamed, with the typed title and the server's answer.
export interface RenameState {
  id: string
  draft: string
  error: string | null
  saving: boolean
}

interface HistoryListProps {
  items: DebateHistoryEntry[]
  // The catalog, for party colors and handles; may be empty.
  parties: Party[]
  models: ModelProfile[]
  rename: RenameState | null
  // Outcome of the last action per entry (duplicate or export errors).
  messages: Record<string, string>
  // Entries with an action in flight.
  busy: Record<string, boolean>
  onOpen: (id: string) => void
  onRenameStart: (entry: DebateHistoryEntry) => void
  onRenameChange: (draft: string) => void
  onRenameSubmit: () => void
  onRenameCancel: () => void
  onDuplicate: (id: string) => void
  onExport: (id: string, format: ExportFormat) => void
  onDelete: (entry: DebateHistoryEntry) => void
}

function partyBadge(
  party: DebateHistoryEntry['parties'][number],
  catalog: Party[],
) {
  const known = catalog.find((candidate) => candidate.id === party.id)
  const name = party.name ?? known?.name ?? party.id
  return (
    <PartyBadge
      name={name}
      acronym={known?.acronym ?? party.id}
      color={known?.color ?? NEUTRAL_PARTY_COLOR}
    />
  )
}

export function HistoryList({
  items,
  parties,
  models,
  rename,
  messages,
  busy,
  onOpen,
  onRenameStart,
  onRenameChange,
  onRenameSubmit,
  onRenameCancel,
  onDuplicate,
  onExport,
  onDelete,
}: HistoryListProps) {
  const submitRename = (event: FormEvent) => {
    event.preventDefault()
    onRenameSubmit()
  }

  return (
    <ul className="history-list">
      {items.map((entry) => {
        const titleId = `history-title-${entry.id}`
        const renaming = rename?.id === entry.id ? rename : null
        const pending = busy[entry.id] ?? false
        return (
          <li key={entry.id}>
            <article className="history-entry" aria-labelledby={titleId}>
              <h3 id={titleId}>{entry.title}</h3>
              <p className="history-topic">{entry.question}</p>
              {renaming !== null && (
                <form className="history-rename" onSubmit={submitRename}>
                  <label htmlFor={`rename-${entry.id}`}>Nuevo título</label>
                  <input
                    id={`rename-${entry.id}`}
                    type="text"
                    value={renaming.draft}
                    aria-invalid={renaming.error !== null}
                    aria-describedby={
                      renaming.error === null
                        ? undefined
                        : `rename-error-${entry.id}`
                    }
                    onChange={(event) => onRenameChange(event.target.value)}
                  />
                  {renaming.error !== null && (
                    <p
                      id={`rename-error-${entry.id}`}
                      className="field-error"
                      role="alert"
                    >
                      {renaming.error}
                    </p>
                  )}
                  <div className="history-actions">
                    <button type="submit" disabled={renaming.saving}>
                      Guardar
                    </button>
                    <button
                      type="button"
                      className="secondary"
                      onClick={onRenameCancel}
                    >
                      Cancelar
                    </button>
                  </div>
                </form>
              )}
              <dl className="history-fields">
                <div>
                  <dt>Partidos</dt>
                  <dd>
                    <ul
                      className="party-badges"
                      aria-label="Partidos participantes"
                    >
                      {entry.parties.map((party) => (
                        <li key={party.id}>{partyBadge(party, parties)}</li>
                      ))}
                    </ul>
                  </dd>
                </div>
                <div>
                  <dt>Creado</dt>
                  <dd>{formatDateTime(entry.created_at)}</dd>
                </div>
                <div>
                  <dt>Estado</dt>
                  <dd className={`status status-${entry.status}`}>
                    {STATUS_LABELS[entry.status] ?? entry.status}
                  </dd>
                </div>
                <div>
                  <dt>Rondas completadas</dt>
                  <dd>{String(entry.completed_rounds)}</dd>
                </div>
                <div>
                  <dt>Intervenciones</dt>
                  <dd>{String(entry.intervention_count)}</dd>
                </div>
                <div>
                  <dt>Coste acumulado</dt>
                  <dd>{formatEur(entry.total_cost_eur)}</dd>
                </div>
                <div>
                  <dt>Duración</dt>
                  <dd>{formatDuration(entry.duration_seconds)}</dd>
                </div>
                <div>
                  <dt>Modelo</dt>
                  <dd>{modelLabel(models, entry.model)}</dd>
                </div>
              </dl>
              {messages[entry.id] && (
                <p className="field-error" role="alert">
                  {messages[entry.id]}
                </p>
              )}
              <div className="history-actions">
                <button type="button" onClick={() => onOpen(entry.id)}>
                  Abrir
                </button>
                {renaming === null && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => onRenameStart(entry)}
                  >
                    Renombrar
                  </button>
                )}
                <button
                  type="button"
                  className="secondary"
                  disabled={pending}
                  onClick={() => onDuplicate(entry.id)}
                >
                  Duplicar configuración
                </button>
                {isTerminal(entry.status) && (
                  <>
                    <button
                      type="button"
                      className="secondary"
                      disabled={pending}
                      onClick={() => onExport(entry.id, 'markdown')}
                    >
                      Exportar Markdown
                    </button>
                    <button
                      type="button"
                      className="secondary"
                      disabled={pending}
                      onClick={() => onExport(entry.id, 'json')}
                    >
                      Exportar JSON
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="danger"
                  onClick={() => onDelete(entry)}
                >
                  Eliminar
                </button>
              </div>
            </article>
          </li>
        )
      })}
    </ul>
  )
}

interface HistoryPagerProps {
  total: number
  offset: number
  limit: number
  onPage: (offset: number) => void
}

export function HistoryPager({ total, offset, limit, onPage }: HistoryPagerProps) {
  const pages = Math.max(1, Math.ceil(total / limit))
  const page = Math.min(pages, Math.floor(offset / limit) + 1)
  return (
    <nav className="history-pager" aria-label="Paginación del historial">
      <button
        type="button"
        className="secondary"
        disabled={page <= 1}
        onClick={() => onPage(Math.max(0, offset - limit))}
      >
        Anterior
      </button>
      <span>
        {`Página ${page} de ${pages} · ${total} ${total === 1 ? 'debate' : 'debates'}`}
      </span>
      <button
        type="button"
        className="secondary"
        disabled={page >= pages}
        onClick={() => onPage(offset + limit)}
      >
        Siguiente
      </button>
    </nav>
  )
}
