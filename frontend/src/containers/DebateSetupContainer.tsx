import { useEffect, useState } from 'react'
import {
  ApiError,
  createDebate,
  fetchModels,
  getDebateDefaults,
  listParties,
} from '../api/client.ts'
import type {
  DebateCreateInput,
  DebateDefaults,
  ModelProfile,
  Party,
} from '../api/types.ts'
import { DebateSetupForm } from '../components/DebateSetupForm.tsx'

interface DebateSetupContainerProps {
  onCreated: (debateId: string) => void
}

type Catalog =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | {
      kind: 'ready'
      parties: Party[]
      defaults: DebateDefaults
      models: ModelProfile[]
    }

// Server messages shown next to their form field, not in the list.
const FIELD_ERRORS = [
  'config.model',
  'config.max_words_per_intervention',
  // No indexed document: every debate is documentary.
  'config',
]

const NO_MODELS = 'No hay modelos disponibles para crear un debate.'

function messagesOf(error: unknown): string[] {
  return error instanceof ApiError
    ? error.messages
    : ['Se produjo un error inesperado.']
}

export function DebateSetupContainer({ onCreated }: DebateSetupContainerProps) {
  const [catalog, setCatalog] = useState<Catalog>({ kind: 'loading' })
  const [submitting, setSubmitting] = useState(false)
  const [serverErrors, setServerErrors] = useState<string[]>([])
  const [serverFieldErrors, setServerFieldErrors] = useState<
    Record<string, string>
  >({})

  useEffect(() => {
    let active = true
    // A debate is never created without a model: no list, no form.
    Promise.all([listParties(), getDebateDefaults(), fetchModels()]).then(
      ([parties, defaults, models]) => {
        if (!active) return
        setCatalog(
          !Array.isArray(models) || models.length === 0
            ? { kind: 'failed', message: NO_MODELS }
            : { kind: 'ready', parties, defaults, models },
        )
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

  const handleSubmit = async (input: DebateCreateInput) => {
    setSubmitting(true)
    setServerErrors([])
    setServerFieldErrors({})
    try {
      const debate = await createDebate(input)
      onCreated(debate.id)
    } catch (error) {
      const fields: Record<string, string> = {}
      if (error instanceof ApiError) {
        for (const field of FIELD_ERRORS) {
          const message = error.fieldErrors[field]
          if (message !== undefined) fields[field] = message
        }
      }
      const shown = Object.values(fields)
      setServerFieldErrors(fields)
      setServerErrors(
        messagesOf(error).filter((message) => !shown.includes(message)),
      )
      setSubmitting(false)
    }
  }

  if (catalog.kind === 'loading') {
    return <p role="status">Cargando partidos…</p>
  }
  if (catalog.kind === 'failed') {
    return <p role="alert">{catalog.message}</p>
  }
  return (
    <section aria-labelledby="setup-title">
      <h2 id="setup-title">Nuevo debate</h2>
      <DebateSetupForm
        parties={catalog.parties}
        defaults={catalog.defaults}
        models={catalog.models}
        submitting={submitting}
        serverErrors={serverErrors}
        serverFieldErrors={serverFieldErrors}
        onSubmit={handleSubmit}
      />
    </section>
  )
}
