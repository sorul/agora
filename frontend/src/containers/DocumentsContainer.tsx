import { useEffect, useState } from 'react'
import {
  ApiError,
  deleteDocument,
  listDocuments,
  listParties,
  reindexDocument,
  updateDocumentMetadata,
  uploadDocument,
} from '../api/client.ts'
import type {
  DocumentIngestOut,
  DocumentMetadataPatch,
  DocumentOut,
  Party,
  UploadOptions,
} from '../api/types.ts'
import {
  DocumentList,
  type MetadataEditing,
  type RowActivity,
} from '../components/DocumentList.tsx'
import { DocumentUploadForm } from '../components/DocumentUploadForm.tsx'
import { INGEST_ACTION_LABELS } from '../debate/labels.ts'

type Catalog =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | { kind: 'ready'; parties: Party[]; documents: DocumentOut[] }

type Outcome = { kind: 'success' | 'error'; message: string } | null

function messagesOf(error: unknown): string[] {
  return error instanceof ApiError
    ? error.messages
    : ['Se produjo un error inesperado.']
}

function ingestOutcome({ action, document }: DocumentIngestOut): Outcome {
  const text = `${INGEST_ACTION_LABELS[action]}: ${document.filename}`
  if (action === 'failed') {
    const reason = document.error_message ? ` ${document.error_message}` : ''
    return { kind: 'error', message: `${text}.${reason}` }
  }
  return { kind: 'success', message: text }
}

function hasVersions(document: DocumentOut | undefined): boolean {
  return (document?.versions?.length ?? 0) > 0
}

// Replaces the document by id, keeping the backend's filename order.
function upsert(documents: DocumentOut[], value: DocumentOut): DocumentOut[] {
  return [...documents.filter((d) => d.id !== value.id), value].sort((a, b) =>
    a.filename.localeCompare(b.filename),
  )
}

export function DocumentsContainer() {
  const [catalog, setCatalog] = useState<Catalog>({ kind: 'loading' })
  const [uploading, setUploading] = useState(false)
  const [activity, setActivity] = useState<Record<string, RowActivity>>({})
  const [outcome, setOutcome] = useState<Outcome>(null)
  const [editing, setEditing] = useState<MetadataEditing | null>(null)

  useEffect(() => {
    let active = true
    Promise.all([listParties(), listDocuments()]).then(
      ([parties, documents]) => {
        if (active) setCatalog({ kind: 'ready', parties, documents })
      },
      (error: unknown) => {
        if (active) {
          setCatalog({ kind: 'failed', message: messagesOf(error).join(' ') })
        }
      },
    )
    return () => {
      active = false
    }
  }, [])

  const updateDocuments = (change: (list: DocumentOut[]) => DocumentOut[]) =>
    setCatalog((current) =>
      current.kind === 'ready'
        ? { ...current, documents: change(current.documents) }
        : current,
    )

  // Other versions of a source list this one too: reload them all.
  const refreshVersions = () =>
    listDocuments().then(
      (list) => updateDocuments(() => list),
      () => {},
    )

  const setRow = (id: string, value: RowActivity | null) =>
    setActivity((current) => {
      const next = { ...current }
      if (value === null) delete next[id]
      else next[id] = value
      return next
    })

  const errorOutcome = (error: unknown, documents: DocumentOut[]): Outcome => {
    if (error instanceof ApiError && error.duplicateOf !== null) {
      const existing = documents.find((d) => d.id === error.duplicateOf)
      if (existing) {
        return {
          kind: 'error',
          message: `Este contenido ya está guardado como «${existing.filename}».`,
        }
      }
    }
    return { kind: 'error', message: messagesOf(error).join(' ') }
  }

  if (catalog.kind === 'loading') {
    return <p role="status">Cargando documentos…</p>
  }
  if (catalog.kind === 'failed') {
    return <p role="alert">{catalog.message}</p>
  }
  const { parties, documents } = catalog

  const handleUpload = async (file: File, options: UploadOptions) => {
    setUploading(true)
    setOutcome(null)
    try {
      const result = await uploadDocument(file, options)
      updateDocuments((list) => upsert(list, result.document))
      setOutcome(ingestOutcome(result))
      if (hasVersions(result.document)) void refreshVersions()
      return true
    } catch (error) {
      setOutcome(errorOutcome(error, documents))
      return false
    } finally {
      setUploading(false)
    }
  }

  const handleReindex = async (document: DocumentOut) => {
    setRow(document.id, 'reindexing')
    setOutcome(null)
    try {
      const result = await reindexDocument(document.id)
      updateDocuments((list) => upsert(list, result.document))
      setOutcome(ingestOutcome(result))
    } catch (error) {
      setOutcome(errorOutcome(error, documents))
    } finally {
      setRow(document.id, null)
    }
  }

  const handleDelete = async (document: DocumentOut) => {
    const confirmed = window.confirm(
      `¿Eliminar «${document.filename}»? Se borrará del índice local.`,
    )
    if (!confirmed) {
      return
    }
    setRow(document.id, 'deleting')
    setOutcome(null)
    try {
      await deleteDocument(document.id)
      updateDocuments((list) => list.filter((d) => d.id !== document.id))
      setOutcome({
        kind: 'success',
        message: `Documento eliminado: ${document.filename}`,
      })
    } catch (error) {
      setOutcome(errorOutcome(error, documents))
    } finally {
      setRow(document.id, null)
    }
  }

  const handleSaveMetadata = async (
    document: DocumentOut,
    patch: DocumentMetadataPatch,
  ) => {
    if (Object.keys(patch).length === 0) {
      setEditing(null)
      setOutcome({
        kind: 'success',
        message: `Sin cambios en los metadatos: ${document.filename}`,
      })
      return
    }
    setRow(document.id, 'saving')
    setOutcome(null)
    try {
      const saved = await updateDocumentMetadata(document.id, patch)
      updateDocuments((list) => upsert(list, saved))
      setEditing(null)
      setOutcome({
        kind: 'success',
        message: `Metadatos actualizados: ${saved.filename}`,
      })
      if (hasVersions(document) || hasVersions(saved)) void refreshVersions()
    } catch (error) {
      const fieldErrors = error instanceof ApiError ? error.fieldErrors : {}
      setEditing({ documentId: document.id, fieldErrors })
      setOutcome(errorOutcome(error, documents))
    } finally {
      setRow(document.id, null)
    }
  }

  return (
    <section className="documents" aria-labelledby="documents-title">
      <h2 id="documents-title">Documentos locales</h2>
      <p className="hint">
        Los documentos se procesan y se indexan en este equipo; no se envían a
        servicios externos.
      </p>
      <DocumentUploadForm
        parties={parties}
        busy={uploading}
        onUpload={handleUpload}
      />
      {outcome !== null &&
        (outcome.kind === 'error' ? (
          <p className="doc-outcome server-errors" role="alert">
            {outcome.message}
          </p>
        ) : (
          <p className="doc-outcome" role="status">
            {outcome.message}
          </p>
        ))}
      <DocumentList
        documents={documents}
        parties={parties}
        activity={activity}
        locked={uploading}
        onReindex={handleReindex}
        onDelete={handleDelete}
        editing={editing}
        onEditMetadata={(document) =>
          setEditing({ documentId: document.id, fieldErrors: {} })
        }
        onCancelMetadata={() => setEditing(null)}
        onSaveMetadata={handleSaveMetadata}
      />
    </section>
  )
}
