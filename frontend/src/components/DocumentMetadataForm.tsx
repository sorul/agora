import { type FormEvent, useId, useState } from 'react'
import type { DocumentMetadataPatch, DocumentOut } from '../api/types.ts'
import { METADATA_FIELD_LABELS } from '../debate/labels.ts'
import {
  METADATA_FIELDS,
  metadataPatch,
  storedMetadata,
} from '../ui/documentMetadata.ts'

interface DocumentMetadataFormProps {
  document: DocumentOut
  busy: boolean
  // Validation message per field, from the server.
  fieldErrors: Record<string, string>
  onSubmit: (patch: DocumentMetadataPatch) => void
  onCancel: () => void
}

// Edits the dates, version and source title of one document. Unknown
// values stay empty: nothing is filled in for the user.
export function DocumentMetadataForm({
  document,
  busy,
  fieldErrors,
  onSubmit,
  onCancel,
}: DocumentMetadataFormProps) {
  const [values, setValues] = useState(() => storedMetadata(document))
  const prefix = useId()

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    onSubmit(metadataPatch(document, values))
  }

  return (
    <form
      className="metadata-form"
      aria-label={`Fechas y versión de ${document.filename}`}
      onSubmit={handleSubmit}
      noValidate
    >
      <p className="hint">
        Vacía un campo para borrarlo. Deja vacío lo que no se conozca.
      </p>
      <div className="upload-options">
        {METADATA_FIELDS.map(({ name, type, max }) => {
          const id = `${prefix}-${name}`
          const error = fieldErrors[name]
          return (
            <div className="field" key={name}>
              <label htmlFor={id}>{METADATA_FIELD_LABELS[name]}</label>
              <input
                id={id}
                type={type}
                maxLength={max}
                value={values[name]}
                aria-invalid={error !== undefined}
                aria-describedby={
                  error === undefined ? undefined : `${id}-error`
                }
                onChange={(e) =>
                  setValues((current) => ({
                    ...current,
                    [name]: e.target.value,
                  }))
                }
              />
              {error !== undefined && (
                <p id={`${id}-error`} className="field-error">
                  {error}
                </p>
              )}
            </div>
          )
        })}
      </div>
      <div className="document-actions">
        <button type="submit" disabled={busy}>
          {busy ? 'Guardando…' : 'Guardar metadatos'}
        </button>
        <button type="button" className="secondary" onClick={onCancel}>
          Cancelar
        </button>
      </div>
    </form>
  )
}
