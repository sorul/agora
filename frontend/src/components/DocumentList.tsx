import type { DocumentOut, Party } from '../api/types.ts'
import {
  DOCUMENT_STATUS_LABELS,
  FORMAT_LABELS,
  SOURCE_TYPE_LABELS,
} from '../debate/labels.ts'
import { PartyBadge } from './PartyBadge.tsx'

export type RowActivity = 'reindexing' | 'deleting'

interface DocumentListProps {
  documents: DocumentOut[]
  parties: Party[]
  // Request in flight per document id.
  activity: Record<string, RowActivity>
  // Disables every action, e.g. while an upload runs.
  locked: boolean
  onReindex: (document: DocumentOut) => void
  onDelete: (document: DocumentOut) => void
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
}

function countsText(document: DocumentOut): string {
  const chunks = plural(document.chunk_count, 'fragmento', 'fragmentos')
  return document.page_count === null
    ? chunks
    : `${plural(document.page_count, 'página', 'páginas')} · ${chunks}`
}

function statusLabel(document: DocumentOut): string {
  return document.stale
    ? DOCUMENT_STATUS_LABELS.stale
    : DOCUMENT_STATUS_LABELS[document.status]
}

export function DocumentList({
  documents,
  parties,
  activity,
  locked,
  onReindex,
  onDelete,
}: DocumentListProps) {
  if (documents.length === 0) {
    return <p className="hint">Todavía no hay documentos.</p>
  }
  // A party missing from the active catalog still shows its id.
  const partyLabel = (id: string | null) => {
    const party = parties.find((p) => p.id === id)
    if (party === undefined) {
      return <span>{id ?? 'Sin partido'}</span>
    }
    return (
      <PartyBadge name={party.name} acronym={party.acronym} color={party.color} />
    )
  }
  return (
    <ul className="document-list" aria-label="Documentos locales">
      {documents.map((document) => {
        const current = activity[document.id]
        const status = document.stale ? 'stale' : document.status
        return (
          <li key={document.id} aria-label={document.filename}>
            <div className="document-head">
              <strong>{document.filename}</strong>
              <span className={`doc-status doc-status-${status}`}>
                {statusLabel(document)}
              </span>
            </div>
            <p className="meta document-meta">
              {partyLabel(document.party_id)}
              <span>{FORMAT_LABELS[document.format]}</span>
              <span>{SOURCE_TYPE_LABELS[document.source_type]}</span>
              <span>{countsText(document)}</span>
            </p>
            {document.status === 'failed' && document.error_message && (
              <p className="doc-error">{document.error_message}</p>
            )}
            <div className="document-actions">
              <button
                type="button"
                className="secondary"
                disabled={locked || current !== undefined}
                onClick={() => onReindex(document)}
              >
                {current === 'reindexing' ? 'Reindexando…' : 'Reindexar'}
              </button>
              <button
                type="button"
                className="danger"
                disabled={locked || current !== undefined}
                onClick={() => onDelete(document)}
              >
                {current === 'deleting' ? 'Eliminando…' : 'Eliminar'}
              </button>
            </div>
          </li>
        )
      })}
    </ul>
  )
}
