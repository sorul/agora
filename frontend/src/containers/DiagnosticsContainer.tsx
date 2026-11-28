import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { ApiError, exportDiagnostics, getDiagnostics } from '../api/client.ts'
import type { Party } from '../api/types.ts'
import {
  type DiagnosticsLoad,
  DiagnosticsPanel,
} from '../components/DiagnosticsPanel.tsx'
import { saveFile } from '../ui/download.ts'

interface DiagnosticsContainerProps {
  debateId: string
  participants: Party[]
  // Changes when the costs move (`cost.updated`): refetch while open.
  refreshKey?: string | null
}

// Collapsed by default, so the debate stays the main view. Fetches on
// open, on "Actualizar" and when `refreshKey` changes while open; older
// data stays on screen during a refresh.
export function DiagnosticsContainer({
  debateId,
  participants,
  refreshKey = null,
}: DiagnosticsContainerProps) {
  const [open, setOpen] = useState(false)
  const [load, setLoad] = useState<DiagnosticsLoad>({ status: 'loading' })
  const [refreshing, setRefreshing] = useState(false)
  const latest = useRef(0)
  const bodyId = useId()

  // State is only set when the request settles (never synchronously in
  // the effect); the latest request wins.
  const request = useCallback(() => {
    const id = ++latest.current
    getDiagnostics(debateId).then(
      (data) => {
        if (id !== latest.current) return
        setLoad({ status: 'loaded', data })
        setRefreshing(false)
      },
      (error: unknown) => {
        if (id !== latest.current) return
        setLoad({
          status: 'error',
          message:
            error instanceof ApiError
              ? error.messages.join(' ')
              : 'error inesperado.',
        })
        setRefreshing(false)
      },
    )
  }, [debateId])

  useEffect(() => {
    if (open) request()
  }, [open, refreshKey, request])

  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)

  const exportFile = async () => {
    setExporting(true)
    setExportError(null)
    try {
      const file = await exportDiagnostics(debateId)
      saveFile(file.blob, file.filename)
    } catch (error) {
      setExportError(
        error instanceof ApiError
          ? error.messages.join(' ')
          : 'error inesperado.',
      )
    } finally {
      setExporting(false)
    }
  }

  const refresh = () => {
    setRefreshing(true)
    request()
  }

  return (
    <section className="diagnostics" aria-label="Diagnóstico">
      <h3>
        <button
          type="button"
          className="link section-toggle"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          Diagnóstico
        </button>
      </h3>
      {open && (
        <div id={bodyId}>
          <DiagnosticsPanel
            load={load}
            participants={participants}
            onRefresh={refresh}
            refreshing={refreshing}
            onExport={exportFile}
            exporting={exporting}
            exportError={exportError}
          />
        </div>
      )}
    </section>
  )
}
