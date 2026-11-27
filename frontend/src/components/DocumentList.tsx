import type {
  DocumentMetadataPatch,
  DocumentOut,
  DocumentVersionOut,
  Party,
} from '../api/types.ts'
import {
  DOCUMENT_STATUS_LABELS,
  FORMAT_LABELS,
  SOURCE_TYPE_LABELS,
  UNKNOWN_DATE_LABEL,
} from '../debate/labels.ts'
import { DocumentMetadataForm } from './DocumentMetadataForm.tsx'
import { PartyBadge } from './PartyBadge.tsx'

export type RowActivity = 'reindexing' | 'deleting' | 'saving'

// Metadata editing state of one document row.
export interface MetadataEditing {
  documentId: string
  fieldErrors: Record<string, string>
}

interface DocumentListProps {
  documents: DocumentOut[]
  parties: Party[]
  // Request in flight per document id.
  activity: Record<string, RowActivity>
  // Disables every action, e.g. while an upload runs.
  locked: boolean
  onReindex: (document: DocumentOut) => void
  onDelete: (document: DocumentOut) => void
  // The row whose metadata form is open, if any.
  editing?: MetadataEditing | null
  onEditMetadata?: (document: DocumentOut) => void
  onCancelMetadata?: () => void
  onSaveMetadata?: (
    document: DocumentOut,
    patch: DocumentMetadataPatch,
  ) => void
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

// Same rule as the backend: dated oldest first, undated last, then
// version label and id. Chronology only: it never says which is right.
function versionOrder(a: DocumentVersionOut, b: DocumentVersionOut): number {
  const date = (v: DocumentVersionOut) => v.publication_date ?? '\uffff'
  return (
    date(a).localeCompare(date(b)) ||
    (a.document_version ?? '').localeCompare(b.document_version ?? '') ||
    a.document_id.localeCompare(b.document_id)
  )
}

function versionText(v: DocumentVersionOut, self: boolean): string {
  const date = v.publication_date ?? 'fecha desconocida'
  const label = v.document_version === null ? '' : ` · ${v.document_version}`
  return `${self ? 'este documento' : v.filename} (${date}${label})`
}

function SourceVersions({ document }: { document: DocumentOut }) {
  const siblings = document.versions ?? []
  if (siblings.length === 0) {
    return null
  }
  const self: DocumentVersionOut = {
    document_id: document.id,
    filename: document.filename,
    publication_date: document.publication_date ?? null,
    document_version: document.document_version ?? null,
  }
  const all = [...siblings, self].sort(versionOrder)
  return (
    <div className="doc-versions">
      <p>
        {'Versiones de esta fuente: ' +
          all
            .map((v) => versionText(v, v.document_id === document.id))
            .join('; ')}
      </p>
      <p className="hint">
        Ordenadas por fecha de publicación; el orden no indica cuál es la
        correcta.
      </p>
      {document.version_ambiguity === true && (
        <p className="doc-warning">
          Versiones ambiguas: alguna no tiene fecha o comparte fecha con otra
          versión distinta. Revisa sus fechas y versiones.
        </p>
      )}
    </div>
  )
}

function MetadataLine({ document }: { document: DocumentOut }) {
  const published = document.publication_date ?? null
  return (
    <p className="meta document-meta">
      <span>
        {'Publicación: '}
        {published === null ? (
          <em className="doc-date-unknown">{UNKNOWN_DATE_LABEL}</em>
        ) : (
          published
        )}
      </span>
      {document.effective_date && (
        <span>{`Vigencia: ${document.effective_date}`}</span>
      )}
      {document.document_version && (
        <span>{`Versión: ${document.document_version}`}</span>
      )}
      {document.source_title && (
        <span>{`Fuente: ${document.source_title}`}</span>
      )}
    </p>
  )
}

export function DocumentList({
  documents,
  parties,
  activity,
  locked,
  onReindex,
  onDelete,
  editing = null,
  onEditMetadata = () => {},
  onCancelMetadata = () => {},
  onSaveMetadata = () => {},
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
              {document.origin === 'web' && (
                <span
                  className="origin doc-origin-web"
                  title={document.origin_url ?? undefined}
                >
                  Origen: búsqueda web
                </span>
              )}
            </p>
            <MetadataLine document={document} />
            <SourceVersions document={document} />
            {document.status === 'failed' && document.error_message && (
              <p className="doc-error">{document.error_message}</p>
            )}
            {editing?.documentId === document.id && (
              <DocumentMetadataForm
                document={document}
                busy={current === 'saving'}
                fieldErrors={editing.fieldErrors}
                onSubmit={(patch) => onSaveMetadata(document, patch)}
                onCancel={onCancelMetadata}
              />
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
                className="secondary"
                aria-expanded={editing?.documentId === document.id}
                disabled={locked || current !== undefined}
                onClick={() => onEditMetadata(document)}
              >
                Editar fechas y versión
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
