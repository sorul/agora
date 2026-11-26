import { useEffect, useState } from 'react'
import {
  ApiError,
  getSettings,
  resetSetting,
  updateSettings,
} from '../api/client.ts'
import type {
  SettingEntry,
  SettingsPayload,
  SettingValue,
} from '../api/types.ts'
import { SettingsForm } from '../components/SettingsForm.tsx'
import { type DraftValue, draftOf, valueOf } from '../ui/settingValues.ts'
import { cleanServerMessage } from '../ui/serverMessage.ts'

type Load =
  | { kind: 'loading' }
  | { kind: 'failed'; message: string }
  | { kind: 'ready'; settings: SettingsPayload }

function messagesOf(error: unknown): string[] {
  return error instanceof ApiError
    ? error.messages.map(cleanServerMessage)
    : ['Se produjo un error inesperado.']
}

function entriesOf(settings: SettingsPayload): SettingEntry[] {
  return [...settings.application, ...settings.debate_defaults]
}

// Application settings and new-debate defaults (`/api/settings`). Only
// edited values are sent, all or none; secrets never reach the browser.
export function SettingsContainer() {
  const [load, setLoad] = useState<Load>({ kind: 'loading' })
  const [drafts, setDrafts] = useState<Record<string, DraftValue>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [messages, setMessages] = useState<string[]>([])
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    getSettings().then(
      (settings) => {
        if (!active) return
        setLoad(
          Array.isArray(settings?.application) &&
            Array.isArray(settings?.debate_defaults)
            ? { kind: 'ready', settings }
            : { kind: 'failed', message: 'respuesta inesperada del servidor.' },
        )
      },
      (error: unknown) => {
        if (active) {
          setLoad({ kind: 'failed', message: messagesOf(error).join(' ') })
        }
      },
    )
    return () => {
      active = false
    }
  }, [])

  const entries = load.kind === 'ready' ? entriesOf(load.settings) : []

  // Drafts equal to the stored value are not changes.
  const changes: Record<string, SettingValue> = {}
  for (const entry of entries) {
    const draft = drafts[entry.key]
    if (draft === undefined || entry.locked_by_env) continue
    if (draft !== draftOf(entry)) changes[entry.key] = valueOf(entry, draft)
  }

  const change = (key: string, value: DraftValue) => {
    setDrafts((current) => ({ ...current, [key]: value }))
    setSaved(false)
  }

  const apply = (settings: SettingsPayload, keys: string[]) => {
    setLoad({ kind: 'ready', settings })
    setDrafts((current) => {
      const next = { ...current }
      for (const key of keys) delete next[key]
      return next
    })
    setErrors((current) => {
      const next = { ...current }
      for (const key of keys) delete next[key]
      return next
    })
  }

  const save = async () => {
    const keys = Object.keys(changes)
    if (keys.length === 0) return
    setBusy(true)
    setSaved(false)
    setMessages([])
    try {
      apply(await updateSettings(changes), keys)
      setErrors({})
      setSaved(true)
    } catch (error) {
      const fields: Record<string, string> = {}
      if (error instanceof ApiError) {
        for (const [field, message] of Object.entries(error.fieldErrors)) {
          fields[field] = cleanServerMessage(message)
        }
      }
      const shown = Object.values(fields)
      setErrors(fields)
      setMessages(
        messagesOf(error).filter((message) => !shown.includes(message)),
      )
    } finally {
      setBusy(false)
    }
  }

  const reset = async (key: string) => {
    setBusy(true)
    setSaved(false)
    setMessages([])
    try {
      apply(await resetSetting(key), [key])
    } catch (error) {
      setMessages(messagesOf(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="settings-page" aria-labelledby="settings-title">
      <h2 id="settings-title">Configuración</h2>
      {load.kind === 'loading' && (
        <p role="status">Cargando configuración…</p>
      )}
      {load.kind === 'failed' && (
        <p className="alert alert-error" role="alert">
          {`No se pudo cargar la configuración: ${load.message}`}
        </p>
      )}
      {load.kind === 'ready' && (
        <SettingsForm
          application={load.settings.application}
          debateDefaults={load.settings.debate_defaults}
          drafts={drafts}
          errors={errors}
          messages={messages}
          saved={saved}
          busy={busy}
          dirty={Object.keys(changes).length > 0}
          onChange={change}
          onReset={(key) => void reset(key)}
          onSave={() => void save()}
        />
      )}
    </section>
  )
}
