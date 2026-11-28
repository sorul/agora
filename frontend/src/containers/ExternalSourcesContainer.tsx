import { useEffect, useId, useState } from 'react'
import {
  ApiError,
  listExternalSources,
  promoteExternalSource,
} from '../api/client.ts'
import type { ExternalSourceOut, Party } from '../api/types.ts'
import { ConfirmDialog } from '../components/ConfirmDialog.tsx'
import {
  ExternalSourceList,
  type PromotionNote,
} from '../components/ExternalSourceList.tsx'

interface ExternalSourcesContainerProps {
  debateId: string
  // Parties the new local document may be assigned to.
  participants: Party[]
  // Changes as the debate moves (new sources): reload the list.
  refreshKey?: string | null
}

const FAILED = 'No se pudo añadir la fuente al corpus local.'

// Lists the debate's external sources (nothing when it has none) and
// promotes one to the local corpus only after an explicit confirmation.
export function ExternalSourcesContainer({
  debateId,
  participants,
  refreshKey = null,
}: ExternalSourcesContainerProps) {
  const [sources, setSources] = useState<ExternalSourceOut[]>([])
  const [notes, setNotes] = useState<Record<string, PromotionNote>>({})
  const [confirming, setConfirming] = useState<ExternalSourceOut | null>(null)
  const [partyId, setPartyId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const partyFieldId = useId()

  useEffect(() => {
    let active = true
    listExternalSources(debateId).then(
      (listed) => {
        if (active && Array.isArray(listed)) setSources(listed)
      },
      () => {},
    )
    return () => {
      active = false
    }
  }, [debateId, refreshKey])

  if (sources.length === 0) return null

  const open = (source: ExternalSourceOut) => {
    setConfirming(source)
    setPartyId('')
    setError(null)
  }

  const close = () => {
    setConfirming(null)
    setError(null)
  }

  const note = (sourceId: string, value: PromotionNote) =>
    setNotes((current) => ({ ...current, [sourceId]: value }))

  const confirm = async () => {
    if (confirming === null) return
    const source = confirming
    setBusy(true)
    setError(null)
    try {
      await promoteExternalSource(debateId, source.source_id, partyId || null)
      note(source.source_id, { kind: 'promoted' })
      setConfirming(null)
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        note(source.source_id, {
          kind: 'already',
          message: failure.messages.join(' '),
        })
        setConfirming(null)
      } else {
        setError(
          failure instanceof ApiError ? failure.messages.join(' ') : FAILED,
        )
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <ExternalSourceList
        sources={sources}
        participants={participants}
        notes={notes}
        busy={busy}
        onPromote={open}
      />
      {confirming !== null && (
        <ConfirmDialog
          title="Añadir fuente externa al corpus local"
          confirmLabel={busy ? 'Añadiendo…' : 'Añadir al corpus'}
          busy={busy}
          error={error}
          onConfirm={confirm}
          onCancel={close}
        >
          <p>
            {`«${confirming.title || confirming.url}» (${confirming.publisher}) ` +
              'pasará a ser un documento local que todos los debates podrán ' +
              'citar.'}
          </p>
          <p className="hint">
            Ágora no descarga la página: el documento contendrá solo el
            extracto guardado, con su URL, editor y fechas.
          </p>
          <div className="field">
            <label htmlFor={partyFieldId}>Partido (opcional)</label>
            <select
              id={partyFieldId}
              value={partyId}
              disabled={busy}
              onChange={(e) => setPartyId(e.target.value)}
            >
              <option value="">Sin partido</option>
              {participants.map((party) => (
                <option key={party.id} value={party.id}>
                  {`${party.name} (@${party.acronym})`}
                </option>
              ))}
            </select>
          </div>
        </ConfirmDialog>
      )}
    </>
  )
}
