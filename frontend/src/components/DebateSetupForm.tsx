import { type FormEvent, useState } from 'react'
import { parseEurInput } from '../api/format.ts'
import type {
  DebateCreateInput,
  DebateDefaults,
  ModelProfile,
  Party,
} from '../api/types.ts'
import {
  initialModelId,
  isWithinWords,
  modelPriceText,
  wordsForModel,
  wordsRangeMessage,
} from '../debate/models.ts'
import { PartySelector } from './PartySelector.tsx'
import { DebateNotice } from './DebateNotice.tsx'

interface DebateSetupFormProps {
  parties: Party[]
  defaults: DebateDefaults
  // Never empty: the container refuses to show the form without models.
  models: ModelProfile[]
  submitting: boolean
  serverErrors: string[]
  // Server validation messages by dotted body field, shown next to the
  // field (`config.model`, `config.max_words_per_intervention`, `config`
  // for a missing indexed document).
  serverFieldErrors?: Record<string, string>
  onSubmit: (input: DebateCreateInput) => void
}

interface Limits {
  maxWords: string
  maxCost: string
}

type Errors = Partial<
  Record<'question' | 'parties' | 'limits' | 'words', string>
>

const MODEL_FIELD = 'config.model'
const WORDS_FIELD = 'config.max_words_per_intervention'
// Every debate is documentary: the server refuses one without an
// indexed document under `config`.
const DOCUMENTS_FIELD = 'config'

const NO_DOCUMENTS_HINT =
  'Ve a la sección de documentos para subir e indexar uno.'

function validate(
  question: string,
  partyIds: string[],
  limits: Limits,
  profile: ModelProfile,
): Errors {
  const errors: Errors = {}
  if (question.trim() === '') {
    errors.question = 'Escribe la pregunta del debate.'
  }
  if (partyIds.length < 2) {
    errors.parties = 'Selecciona al menos dos partidos.'
  }
  const cost = Number(parseEurInput(limits.maxCost))
  const valid =
    Number.isFinite(cost) && cost > 0
  if (!valid) {
    errors.limits = 'Revisa el límite: el presupuesto debe ser mayor que 0.'
  }
  if (!isWithinWords(limits.maxWords, profile)) {
    errors.words = wordsRangeMessage(profile)
  }
  return errors
}

export function DebateSetupForm({
  parties,
  defaults,
  models,
  submitting,
  serverErrors,
  serverFieldErrors = {},
  onSubmit,
}: DebateSetupFormProps) {
  const [modelId, setModelId] = useState(() =>
    initialModelId(models, defaults.model),
  )
  const profile = models.find((model) => model.id === modelId) ?? models[0]
  const [question, setQuestion] = useState('')
  const [partyIds, setPartyIds] = useState<string[]>([])
  const [limits, setLimits] = useState<Limits>({
    maxWords: String(defaults.max_words_per_intervention),
    maxCost: defaults.max_cost_eur,
  })
  // Older servers omit it; the backend default is on.
  const [factCheck, setFactCheck] = useState(
    defaults.fact_check_enabled ?? true,
  )
  // Older servers omit it; new debates pause to be read by default.
  const [autoPause, setAutoPause] = useState(
    defaults.pause_after_each_intervention ?? true,
  )
  const [errors, setErrors] = useState<Errors>({})

  const toggleParty = (id: string) =>
    setPartyIds((current) =>
      current.includes(id)
        ? current.filter((p) => p !== id)
        : [...current, id],
    )

  // A value that no longer fits the new range falls back to its default.
  const changeModel = (id: string) => {
    const next = models.find((model) => model.id === id)
    if (next === undefined) return
    setModelId(id)
    setLimits((current) => ({
      ...current,
      maxWords: wordsForModel(current.maxWords, next),
    }))
  }

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const found = validate(question, partyIds, limits, profile)
    setErrors(found)
    if (Object.keys(found).length > 0) {
      return
    }
    onSubmit({
      question: question.trim(),
      party_ids: partyIds,
      config: {
        max_words_per_intervention: Number(limits.maxWords),
        max_cost_eur: parseEurInput(limits.maxCost),
        model: profile.id,
        pause_after_each_intervention: autoPause,
        fact_check_enabled: factCheck,
      },
    })
  }

  const modelError = serverFieldErrors[MODEL_FIELD]
  // The local check wins: it describes the value being edited now.
  const wordsError = errors.words ?? serverFieldErrors[WORDS_FIELD]
  const documentsError = serverFieldErrors[DOCUMENTS_FIELD]

  return (
    <form className="setup" onSubmit={handleSubmit} noValidate>
      <DebateNotice factCheck={factCheck} />

      <div className="field">
        <label htmlFor="question">Pregunta del debate</label>
        <textarea
          id="question"
          rows={3}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        {errors.question && <p className="field-error">{errors.question}</p>}
      </div>

      <PartySelector
        parties={parties}
        selected={partyIds}
        onToggle={toggleParty}
        error={errors.parties}
      />

      <fieldset className="field">
        <legend>Documentos y verificación</legend>
        <p className="hint">
          Las intervenciones se apoyan en los documentos locales indexados.
        </p>
        {documentsError && (
          <p role="alert" className="field-error">
            {documentsError} {NO_DOCUMENTS_HINT}
          </p>
        )}
        <label className="toggle">
          <input
            type="checkbox"
            checked={factCheck}
            onChange={(e) => setFactCheck(e.target.checked)}
            aria-describedby="fact-check-help"
          />{' '}
          Verificación de hechos
        </label>
        <p id="fact-check-help" className="hint">
          Tras cada ronda, un verificador independiente evalúa las
          afirmaciones únicamente con los documentos disponibles.
        </p>
      </fieldset>

      <div className="field">
        <label className="toggle">
          <input
            type="checkbox"
            checked={autoPause}
            onChange={(e) => setAutoPause(e.target.checked)}
            aria-describedby="auto-pause-help"
          />{' '}
          Pausar automáticamente tras cada intervención (para poder leer)
        </label>
        <p id="auto-pause-help" className="hint">
          El debate se detiene tras cada intervención hasta que pulses
          «Reanudar».
        </p>
      </div>

      <div className="field">
        <label htmlFor="model">Modelo</label>
        <select
          id="model"
          value={profile.id}
          onChange={(e) => changeModel(e.target.value)}
          aria-describedby={
            modelError ? 'model-help model-error' : 'model-help'
          }
        >
          {models.map((model) => (
            <option key={model.id} value={model.id}>
              {model.label}
            </option>
          ))}
        </select>
        <p id="model-help" className="hint">
          {modelPriceText(profile)}
          {profile.reasoning ? ' Con razonamiento.' : ''}
        </p>
        {modelError && (
          <p id="model-error" className="field-error">
            {modelError}
          </p>
        )}
      </div>

      <fieldset className="field limits">
        <legend>Límites</legend>
        <div>
          <label htmlFor="maxWords">Máximo de palabras por intervención</label>
          <input
            id="maxWords"
            type="number"
            min={profile.min_words}
            max={profile.max_words}
            step={1}
            value={limits.maxWords}
            onChange={(e) =>
              setLimits({ ...limits, maxWords: e.target.value })
            }
            aria-describedby={
              wordsError ? 'maxWords-help maxWords-error' : 'maxWords-help'
            }
          />
          <p id="maxWords-help" className="hint">
            Entre {profile.min_words} y {profile.max_words} con este modelo.
          </p>
          {wordsError && (
            <p id="maxWords-error" className="field-error">
              {wordsError}
            </p>
          )}
        </div>
        <div>
          <label htmlFor="maxCost">Presupuesto máximo (€)</label>
          <input
            id="maxCost"
            type="text"
            inputMode="decimal"
            value={limits.maxCost}
            onChange={(e) => setLimits({ ...limits, maxCost: e.target.value })}
          />
        </div>
        {errors.limits && <p className="field-error">{errors.limits}</p>}
      </fieldset>

      {serverErrors.length > 0 && (
        <ul className="server-errors" role="alert">
          {serverErrors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}

      <button type="submit" disabled={submitting}>
        {submitting ? 'Creando…' : 'Crear debate'}
      </button>
    </form>
  )
}
