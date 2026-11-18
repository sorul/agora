import { type FormEvent, useState } from 'react'
import type {
  MetadataField,
  Party,
  SourceType,
  UploadOptions,
} from '../api/types.ts'
import { METADATA_FIELD_LABELS, SOURCE_TYPE_LABELS } from '../debate/labels.ts'
import { METADATA_FIELDS } from '../ui/documentMetadata.ts'
import { partyColorVars } from '../ui/partyColor.ts'

interface DocumentUploadFormProps {
  parties: Party[]
  busy: boolean
  // Resolves `true` when the upload was accepted, so the form is cleared.
  onUpload: (file: File, options: UploadOptions) => Promise<boolean>
}

const ACCEPTED = '.pdf,.txt,.md,.markdown,.docx'
const SOURCE_TYPES = Object.keys(SOURCE_TYPE_LABELS) as SourceType[]
const NO_METADATA: Record<MetadataField, string> = {
  publication_date: '',
  effective_date: '',
  document_version: '',
  source_title: '',
}

export function DocumentUploadForm({
  parties,
  busy,
  onUpload,
}: DocumentUploadFormProps) {
  const [file, setFile] = useState<File | null>(null)
  const [partyId, setPartyId] = useState('')
  const [sourceType, setSourceType] = useState<SourceType>('reference')
  const [error, setError] = useState<string | null>(null)
  const [metadata, setMetadata] = useState(NO_METADATA)
  const chosen = parties.find((p) => p.id === partyId)
  // Remounts the file input, the only way to clear it.
  const [inputKey, setInputKey] = useState(0)

  // A party suggests its programme; the user can still change it.
  const changeParty = (value: string) => {
    setPartyId(value)
    setSourceType(value === '' ? 'reference' : 'party_program')
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (file === null) {
      setError('Selecciona un archivo.')
      return
    }
    setError(null)
    const accepted = await onUpload(file, {
      partyId: partyId || undefined,
      sourceType,
      metadata,
    })
    if (accepted) {
      setFile(null)
      setMetadata(NO_METADATA)
      setInputKey((key) => key + 1)
    }
  }

  return (
    <form className="upload" onSubmit={handleSubmit} noValidate>
      <div className="field">
        <label htmlFor="document-file">Archivo</label>
        <input
          key={inputKey}
          id="document-file"
          type="file"
          accept={ACCEPTED}
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <p className="hint">Formatos admitidos: PDF, TXT, Markdown y DOCX.</p>
        {error && <p className="field-error">{error}</p>}
      </div>
      <div className="upload-options">
        <div className="field">
          <label htmlFor="document-party">Partido</label>
          {/* Options cannot be styled reliably; the swatch shows the color. */}
          <div className="party-select">
            {chosen && (
              <span
                className="party-swatch"
                aria-hidden="true"
                data-testid="party-swatch"
                style={partyColorVars(chosen.color)}
              />
            )}
            <select
              id="document-party"
              value={partyId}
              onChange={(e) => changeParty(e.target.value)}
            >
              <option value="">Sin partido</option>
              {parties.map((party) => (
                <option key={party.id} value={party.id}>
                  {`${party.name} (@${party.acronym})`}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="field">
          <label htmlFor="document-source">Tipo de documento</label>
          <select
            id="document-source"
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as SourceType)}
          >
            {SOURCE_TYPES.map((type) => (
              <option key={type} value={type}>
                {SOURCE_TYPE_LABELS[type]}
              </option>
            ))}
          </select>
        </div>
      </div>
      <fieldset className="field">
        <legend>Fechas y versión (opcional)</legend>
        <p className="hint">
          Déjalos vacíos si no se conocen. Los documentos con el mismo título
          de fuente y partido se tratan como versiones de una misma fuente.
        </p>
        <div className="upload-options">
          {METADATA_FIELDS.map(({ name, type, max }) => (
            <div className="field" key={name}>
              <label htmlFor={`upload-${name}`}>
                {METADATA_FIELD_LABELS[name]}
              </label>
              <input
                id={`upload-${name}`}
                type={type}
                maxLength={max}
                value={metadata[name]}
                onChange={(e) =>
                  setMetadata((current) => ({
                    ...current,
                    [name]: e.target.value,
                  }))
                }
              />
            </div>
          ))}
        </div>
      </fieldset>
      <button type="submit" disabled={busy}>
        {busy ? 'Subiendo…' : 'Subir documento'}
      </button>
    </form>
  )
}
