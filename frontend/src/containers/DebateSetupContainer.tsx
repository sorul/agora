import { useEffect, useState } from 'react'
import {
  ApiError,
  createDebate,
  getDebateDefaults,
  listParties,
} from '../api/client.ts'
import type {
  DebateCreateInput,
  DebateDefaults,
  Party,
} from '../api/types.ts'
import { DebateSetupForm } from '../components/DebateSetupForm.tsx'

interface DebateSetupContainerProps {
  onCreated: (debateId: string) => void
}

type Catalog =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | { kind: 'ready'; parties: Party[]; defaults: DebateDefaults }

function messagesOf(error: unknown): string[] {
  return error instanceof ApiError
    ? error.messages
    : ['Se produjo un error inesperado.']
}

export function DebateSetupContainer({ onCreated }: DebateSetupContainerProps) {
  const [catalog, setCatalog] = useState<Catalog>({ kind: 'loading' })
  const [submitting, setSubmitting] = useState(false)
  const [serverErrors, setServerErrors] = useState<string[]>([])

  useEffect(() => {
    let active = true
    Promise.all([listParties(), getDebateDefaults()]).then(
      ([parties, defaults]) => {
        if (active) setCatalog({ kind: 'ready', parties, defaults })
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
    try {
      const debate = await createDebate(input)
      onCreated(debate.id)
    } catch (error) {
      setServerErrors(messagesOf(error))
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
        submitting={submitting}
        serverErrors={serverErrors}
        onSubmit={handleSubmit}
      />
    </section>
  )
}
