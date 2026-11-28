import type { FormEvent } from 'react'
import type { SettingEntry, SettingSource } from '../api/types.ts'
import {
  type DraftValue,
  draftOf,
  SECTION_LABELS,
} from '../ui/settingValues.ts'


const SOURCE_LABELS: Record<SettingSource, string> = {
  default: 'Por defecto',
  override: 'Personalizado',
  env: 'Fijado en .env',
}

const ENV_EXPLANATION =
  'Este valor está fijado en el archivo .env o en el entorno y aquí es ' +
  'de solo lectura: cámbialo allí y reinicia la aplicación.'

const NO_VALUE = '(sin valor)'

function bound(value: number | string | null | undefined): string | null {
  return value === null || value === undefined
    ? null
    : String(value).replace('.', ',')
}

function boundsText(entry: SettingEntry): string | null {
  const parts = [
    bound(entry.minimum) && `mínimo ${bound(entry.minimum)}`,
    bound(entry.exclusive_minimum) &&
      `mayor que ${bound(entry.exclusive_minimum)}`,
    bound(entry.maximum) && `máximo ${bound(entry.maximum)}`,
    bound(entry.exclusive_maximum) &&
      `menor que ${bound(entry.exclusive_maximum)}`,
  ].filter((part): part is string => typeof part === 'string')
  return parts.length === 0 ? null : `Valores admitidos: ${parts.join(', ')}.`
}

function defaultText(entry: SettingEntry): string {
  if (entry.default === null) return `Por defecto: ${NO_VALUE}.`
  if (typeof entry.default === 'boolean') {
    return `Por defecto: ${entry.default ? 'activado' : 'desactivado'}.`
  }
  const text = String(entry.default)
  const decimal = entry.type === 'decimal' || entry.type === 'number'
  return `Por defecto: ${decimal ? text.replace('.', ',') : text}.`
}

interface SettingFieldProps {
  entry: SettingEntry
  draft: DraftValue
  error?: string
  busy: boolean
  onChange: (value: DraftValue) => void
  onReset: () => void
}

function SettingInput({
  entry,
  draft,
  busy,
  onChange,
  describedBy,
}: Omit<SettingFieldProps, 'error' | 'onReset'> & { describedBy: string }) {
  const id = `setting-${entry.key}`
  const disabled = entry.locked_by_env || busy
  if (entry.type === 'boolean') {
    return (
      <label className="toggle">
        <input
          id={id}
          type="checkbox"
          checked={draft === true}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked)}
          aria-describedby={describedBy}
        />{' '}
        {entry.label}
      </label>
    )
  }
  const label = <label htmlFor={id}>{entry.label}</label>
  if (entry.choices !== null && entry.choices !== undefined) {
    return (
      <>
        {label}
        <select
          id={id}
          value={String(draft)}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
          aria-describedby={describedBy}
        >
          {entry.nullable && <option value="">{NO_VALUE}</option>}
          {entry.choices.map((choice) => (
            <option key={choice} value={choice}>
              {choice}
            </option>
          ))}
        </select>
      </>
    )
  }
  const numeric = entry.type === 'integer' || entry.type === 'number'
  return (
    <>
      {label}
      <input
        id={id}
        type={numeric ? 'number' : 'text'}
        inputMode={entry.type === 'decimal' ? 'decimal' : undefined}
        step={entry.type === 'integer' ? 1 : numeric ? 'any' : undefined}
        min={numeric ? (entry.minimum ?? undefined) : undefined}
        max={numeric ? (entry.maximum ?? undefined) : undefined}
        value={String(draft)}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        aria-describedby={describedBy}
      />
    </>
  )
}

function SettingField(props: SettingFieldProps) {
  const { entry, error, busy, onReset } = props
  const helpId = `setting-${entry.key}-help`
  const errorId = `setting-${entry.key}-error`
  const bounds = boundsText(entry)
  return (
    <div className="setting field">
      <SettingInput
        {...props}
        describedBy={error ? `${helpId} ${errorId}` : helpId}
      />
      <div className="setting-badges">
        <span className={`badge setting-source setting-source-${entry.source}`}>
          {SOURCE_LABELS[entry.source]}
        </span>
        {entry.requires_restart && (
          <span className="badge setting-restart">Requiere reiniciar</span>
        )}
        {entry.pending_restart && (
          <span className="badge setting-pending">
            Pendiente de reinicio
          </span>
        )}
      </div>
      <div id={helpId} className="hint">
        <p>{entry.description}</p>
        <p>{[defaultText(entry), bounds].filter(Boolean).join(' ')}</p>
        {entry.locked_by_env && <p>{ENV_EXPLANATION}</p>}
        {entry.pending_restart && (
          <p>
            El valor guardado se aplicará cuando se reinicie la aplicación.
          </p>
        )}
      </div>
      {error && (
        <p id={errorId} className="field-error">
          {error}
        </p>
      )}
      {entry.source === 'override' && !entry.locked_by_env && (
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={onReset}
        >
          Restablecer valor por defecto
        </button>
      )}
    </div>
  )
}

interface SettingsGroupProps {
  id: string
  title: string
  intro: string
  entries: SettingEntry[]
  drafts: Record<string, DraftValue>
  errors: Record<string, string>
  busy: boolean
  onChange: (key: string, value: DraftValue) => void
  onReset: (key: string) => void
}

// One group (application or new-debate defaults), by section in the
// order the server lists them.
export function SettingsGroup({
  id,
  title,
  intro,
  entries,
  drafts,
  errors,
  busy,
  onChange,
  onReset,
}: SettingsGroupProps) {
  const sections: string[] = []
  for (const entry of entries) {
    if (!sections.includes(entry.section)) sections.push(entry.section)
  }
  return (
    <section className="settings-group" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      <p className="hint">{intro}</p>
      {entries.length === 0 && (
        <p className="hint">No hay ajustes en este grupo.</p>
      )}
      {sections.map((section) => (
        <fieldset key={section} className="settings-section">
          <legend>{SECTION_LABELS[section] ?? section}</legend>
          {entries
            .filter((entry) => entry.section === section)
            .map((entry) => (
              <SettingField
                key={entry.key}
                entry={entry}
                draft={drafts[entry.key] ?? draftOf(entry)}
                error={errors[entry.key]}
                busy={busy}
                onChange={(value) => onChange(entry.key, value)}
                onReset={() => onReset(entry.key)}
              />
            ))}
        </fieldset>
      ))}
    </section>
  )
}

interface SettingsFormProps {
  application: SettingEntry[]
  debateDefaults: SettingEntry[]
  drafts: Record<string, DraftValue>
  errors: Record<string, string>
  messages: string[]
  saved: boolean
  busy: boolean
  dirty: boolean
  onChange: (key: string, value: DraftValue) => void
  onReset: (key: string) => void
  onSave: () => void
}

export function SettingsForm({
  application,
  debateDefaults,
  drafts,
  errors,
  messages,
  saved,
  busy,
  dirty,
  onChange,
  onReset,
  onSave,
}: SettingsFormProps) {
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    onSave()
  }
  const shared = { drafts, errors, busy, onChange, onReset }
  return (
    <form className="settings" onSubmit={submit} noValidate>
      <p className="hint">
        Solo se muestran ajustes no sensibles. Las claves de API y demás
        credenciales se gestionan únicamente en el archivo .env, que nunca se
        modifica desde aquí. El servidor valida cada valor.
      </p>
      <SettingsGroup
        id="settings-application"
        title="Aplicación"
        intro={
          'Ajustes de toda la aplicación. Los marcados con «Requiere ' +
          'reiniciar» se aplican al reiniciarla.'
        }
        entries={application}
        {...shared}
      />
      <SettingsGroup
        id="settings-debate-defaults"
        title="Valores por defecto de los debates nuevos"
        intro={
          'Valores iniciales del formulario de debate nuevo; cada debate ' +
          'puede cambiarlos. No afectan a los debates ya creados.'
        }
        entries={debateDefaults}
        {...shared}
      />
      {messages.length > 0 && (
        <ul className="server-errors" role="alert">
          {messages.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
      {saved && (
        <p className="alert" role="status">
          Cambios guardados.
        </p>
      )}
      <button type="submit" disabled={busy || !dirty}>
        {busy ? 'Guardando…' : 'Guardar cambios'}
      </button>
    </form>
  )
}
