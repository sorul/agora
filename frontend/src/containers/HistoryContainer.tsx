import { useEffect, useState } from 'react'
import {
  ApiError,
  deleteDebate,
  duplicateDebate,
  exportDebate,
  fetchModels,
  listDebates,
  listParties,
  renameDebate,
} from '../api/client.ts'
import type {
  DebateHistoryEntry,
  DebateHistoryPage,
  ExportFormat,
  ModelProfile,
  Party,
} from '../api/types.ts'
import { ConfirmDialog } from '../components/ConfirmDialog.tsx'
import { HistoryFilters } from '../components/HistoryFilters.tsx'
import {
  HistoryList,
  HistoryPager,
  type RenameState,
} from '../components/HistoryList.tsx'
import { saveFile } from '../ui/download.ts'
import {
  EMPTY_HISTORY_FILTERS,
  type HistoryFilterValues,
} from '../ui/historyFilters.ts'

const HISTORY_PAGE_SIZE = 20

interface HistoryContainerProps {
  // Opens a stored debate in «Debate activo» (never starting it).
  onOpen: (debateId: string) => void
  // A duplicated configuration, ready to start.
  onDuplicated: (debateId: string) => void
  onDeleted: (debateId: string) => void
}

type Load =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | { kind: 'ready'; page: DebateHistoryPage }

interface DeleteState {
  entry: DebateHistoryEntry
  busy: boolean
  error: string | null
}

// Pydantic prefixes validator messages; the Spanish text follows.
function clean(message: string): string {
  return message.replace(/^Value error, /, '')
}

function messageOf(error: unknown, field?: string): string {
  if (!(error instanceof ApiError)) return 'Se produjo un error inesperado.'
  const fieldMessage = field === undefined ? undefined : error.fieldErrors[field]
  return clean(fieldMessage ?? error.messages.map(clean).join(' '))
}

function isFiltered(filters: HistoryFilterValues): boolean {
  return (
    filters.q.trim() !== '' ||
    filters.partyIds.length > 0 ||
    filters.status !== '' ||
    filters.createdFrom !== '' ||
    filters.createdTo !== ''
  )
}

export function HistoryContainer({
  onOpen,
  onDuplicated,
  onDeleted,
}: HistoryContainerProps) {
  const [draft, setDraft] = useState<HistoryFilterValues>(EMPTY_HISTORY_FILTERS)
  const [applied, setApplied] =
    useState<HistoryFilterValues>(EMPTY_HISTORY_FILTERS)
  const [offset, setOffset] = useState(0)
  const [reloadKey, setReloadKey] = useState(0)
  const [load, setLoad] = useState<Load>({ kind: 'loading' })
  const [parties, setParties] = useState<Party[]>([])
  const [models, setModels] = useState<ModelProfile[]>([])
  const [rename, setRename] = useState<RenameState | null>(null)
  const [messages, setMessages] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<Record<string, boolean>>({})
  const [deleting, setDeleting] = useState<DeleteState | null>(null)

  // The catalog only adds colors and model names; the list works without.
  useEffect(() => {
    let active = true
    listParties().then(
      (listed) => {
        if (active && Array.isArray(listed)) setParties(listed)
      },
      () => {},
    )
    fetchModels().then(
      (listed) => {
        if (active && Array.isArray(listed)) setModels(listed)
      },
      () => {},
    )
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    let active = true
    listDebates({
      q: applied.q,
      partyIds: applied.partyIds,
      statuses: applied.status === '' ? [] : [applied.status],
      createdFrom: applied.createdFrom,
      createdTo: applied.createdTo,
      sort: applied.sort,
      order: applied.order,
      limit: HISTORY_PAGE_SIZE,
      offset,
    }).then(
      (page) => {
        if (!active) return
        // The last entry of a later page was deleted: step back.
        if (page.items.length === 0 && offset > 0) {
          setOffset(Math.max(0, offset - HISTORY_PAGE_SIZE))
          return
        }
        setLoad({ kind: 'ready', page })
      },
      (error: unknown) => {
        if (active) setLoad({ kind: 'failed', message: messageOf(error) })
      },
    )
    return () => {
      active = false
    }
  }, [applied, offset, reloadKey])

  const reload = () => setReloadKey((key) => key + 1)
  const setMessage = (id: string, message: string | null) =>
    setMessages((current) => {
      const next = { ...current }
      if (message === null) delete next[id]
      else next[id] = message
      return next
    })
  const setBusyFor = (id: string, value: boolean) =>
    setBusy((current) => ({ ...current, [id]: value }))

  const apply = () => {
    setApplied(draft)
    setOffset(0)
  }
  const reset = () => {
    setDraft(EMPTY_HISTORY_FILTERS)
    setApplied(EMPTY_HISTORY_FILTERS)
    setOffset(0)
  }
  const retry = () => {
    setLoad({ kind: 'loading' })
    reload()
  }

  const submitRename = async () => {
    if (rename === null) return
    const { id, draft: title } = rename
    setRename({ ...rename, saving: true, error: null })
    try {
      await renameDebate(id, title)
      setRename(null)
      reload()
    } catch (error) {
      setRename({ id, draft: title, saving: false, error: messageOf(error, 'title') })
    }
  }

  const duplicate = async (id: string) => {
    setBusyFor(id, true)
    setMessage(id, null)
    try {
      const created = await duplicateDebate(id)
      onDuplicated(created.id)
    } catch (error) {
      setMessage(id, messageOf(error, 'config'))
    } finally {
      setBusyFor(id, false)
    }
  }

  const download = async (id: string, format: ExportFormat) => {
    setBusyFor(id, true)
    setMessage(id, null)
    try {
      const file = await exportDebate(id, format)
      saveFile(file.blob, file.filename)
    } catch (error) {
      setMessage(id, messageOf(error))
    } finally {
      setBusyFor(id, false)
    }
  }

  const confirmDelete = async () => {
    if (deleting === null) return
    const { entry } = deleting
    setDeleting({ entry, busy: true, error: null })
    try {
      await deleteDebate(entry.id)
      setDeleting(null)
      onDeleted(entry.id)
      reload()
    } catch (error) {
      setDeleting({ entry, busy: false, error: messageOf(error) })
    }
  }

  return (
    <section className="history" aria-labelledby="history-title">
      <h2 id="history-title">Historial de debates</h2>
      <HistoryFilters
        values={draft}
        parties={parties}
        onChange={setDraft}
        onApply={apply}
        onReset={reset}
      />
      {load.kind === 'loading' && <p role="status">Cargando historial…</p>}
      {load.kind === 'failed' && (
        <div className="alert alert-error" role="alert">
          <p>{`No se pudo cargar el historial: ${load.message}`}</p>
          <button type="button" onClick={retry}>
            Reintentar
          </button>
        </div>
      )}
      {load.kind === 'ready' &&
        (load.page.items.length === 0 ? (
          <p className="empty">
            {isFiltered(applied)
              ? 'Ningún debate coincide con los filtros.'
              : 'Todavía no hay debates.'}
          </p>
        ) : (
          <>
            <HistoryList
              items={load.page.items}
              parties={parties}
              models={models}
              rename={rename}
              messages={messages}
              busy={busy}
              onOpen={onOpen}
              onRenameStart={(entry) =>
                setRename({
                  id: entry.id,
                  draft: entry.title,
                  error: null,
                  saving: false,
                })
              }
              onRenameChange={(text) =>
                setRename((current) =>
                  current === null ? null : { ...current, draft: text },
                )
              }
              onRenameSubmit={submitRename}
              onRenameCancel={() => setRename(null)}
              onDuplicate={duplicate}
              onExport={download}
              onDelete={(entry) =>
                setDeleting({ entry, busy: false, error: null })
              }
            />
            <HistoryPager
              total={load.page.total}
              offset={offset}
              limit={HISTORY_PAGE_SIZE}
              onPage={setOffset}
            />
          </>
        ))}
      {deleting !== null && (
        <ConfirmDialog
          title="¿Eliminar el debate?"
          confirmLabel="Eliminar definitivamente"
          busy={deleting.busy}
          error={deleting.error}
          onConfirm={confirmDelete}
          onCancel={() => setDeleting(null)}
        >
          <p>
            {`Se eliminará «${deleting.entry.title}» con sus intervenciones, ` +
              'verificaciones y costes. Los documentos, los partidos y los ' +
              'demás debates no cambian. Esta acción no se puede deshacer.'}
          </p>
          <p className="hint">
            Un debate en curso, en pausa o interrumpido debe detenerse antes.
          </p>
        </ConfirmDialog>
      )}
    </section>
  )
}
