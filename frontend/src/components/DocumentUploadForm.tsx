import { type FormEvent, useState } from 'react'
import type { Party, SourceType, UploadOptions } from '../api/types.ts'
import { SOURCE_TYPE_LABELS } from '../debate/labels.ts'
import { partyColorVars } from '../ui/partyColor.ts'

interface DocumentUploadFormProps {
  parties: Party[]
  busy: boolean
  // Resolves `true` when the upload was accepted, so the form is cleared.
  onUpload: (file: File, options: UploadOptions) => Promise<boolean>
}

const ACCEPTED = '.pdf,.txt,.md,.markdown,.docx'
const SOURCE_TYPES = Object.keys(SOURCE_TYPE_LABELS) as SourceType[]

export function DocumentUploadForm({
  parties,
  busy,
  onUpload,
}: DocumentUploadFormProps) {
  const [file, setFile] = useState<File | null>(null)
  const [partyId, setPartyId] = useState('')
  const [sourceType, setSourceType] = useState<SourceType>('reference')
  const [error, setError] = useState<string | null>(null)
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
    })
    if (accepted) {
      setFile(null)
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
      <button type="submit" disabled={busy}>
        {busy ? 'Subiendo…' : 'Subir documento'}
      </button>
    </form>
  )
}
