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
  Record<'question' | 'parties' | 'limits' | 'words' | 'memory', string>
>

function validMemory(value: string): boolean {
  const number = Number(value)
  return value.trim() !== '' && Number.isInteger(number) && number >= 1
}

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
  memoryRecent: string,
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
  if (!validMemory(memoryRecent)) {
    errors.memory = 'La memoria reciente debe incluir al menos 1 intervención.'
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
  const [memoryRecent, setMemoryRecent] = useState(
    String(defaults.memory_recent_interventions ?? 10),
  )
  // Older servers omit these; the backend defaults are on.
  const [memorySummary, setMemorySummary] = useState(
    defaults.memory_summary_enabled ?? true,
  )
  const [parallelOpenings, setParallelOpenings] = useState(
    defaults.parallel_openings ?? true,
  )
  // Only offered when a search provider is configured (D5).
  const searchAvailable = defaults.web_search_available === true
  const [webSearch, setWebSearch] = useState(
    searchAvailable && defaults.web_search_enabled,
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
    const found = validate(question, partyIds, limits, profile, memoryRecent)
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
        memory_recent_interventions: Number(memoryRecent),
        memory_summary_enabled: memorySummary,
        parallel_openings: parallelOpenings,
        web_search_enabled: searchAvailable && webSearch,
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
        <label className="toggle">
          <input
            type="checkbox"
            checked={searchAvailable && webSearch}
            disabled={!searchAvailable}
            onChange={(e) => setWebSearch(e.target.checked)}
            aria-describedby="web-search-help"
          />{' '}
          Búsqueda web externa (opcional)
        </label>
        <p id="web-search-help" className="hint">
          {searchAvailable
            ? 'Permite consultar fuentes de internet además de los documentos ' +
              'locales. Las fuentes externas no son de confianza: se marcan ' +
              'como externas, nunca se añaden al índice local y su número y ' +
              'coste están limitados por debate.'
            : 'No disponible: no hay ningún proveedor de búsqueda configurado ' +
              'en el servidor (archivo .env). El debate usará solo los ' +
              'documentos locales.'}
        </p>
      </fieldset>

      <fieldset className="field">
        <legend>Memoria y aperturas</legend>
        <div>
          <label htmlFor="memoryRecent">
            Intervenciones recientes en memoria
          </label>
          <input
            id="memoryRecent"
            type="number"
            min={1}
            step={1}
            value={memoryRecent}
            onChange={(e) => setMemoryRecent(e.target.value)}
            aria-describedby={
              errors.memory
                ? 'memoryRecent-help memoryRecent-error'
                : 'memoryRecent-help'
            }
          />
          <p id="memoryRecent-help" className="hint">
            Cuántas de las últimas intervenciones recibe cada portavoz
            completas al preparar su turno.
          </p>
          {errors.memory && (
            <p id="memoryRecent-error" className="field-error">
              {errors.memory}
            </p>
          )}
        </div>
        <label className="toggle">
          <input
            type="checkbox"
            checked={memorySummary}
            onChange={(e) => setMemorySummary(e.target.checked)}
            aria-describedby="memory-summary-help"
          />{' '}
          Resúmenes de memoria
        </label>
        <p id="memory-summary-help" className="hint">
          Resume las intervenciones más antiguas para que los portavoces las
          tengan presentes sin enviarlas completas (usa llamadas adicionales
          al modelo).
        </p>
        <label className="toggle">
          <input
            type="checkbox"
            checked={parallelOpenings}
            onChange={(e) => setParallelOpenings(e.target.checked)}
            aria-describedby="parallel-openings-help"
          />{' '}
          Aperturas en paralelo
        </label>
        <p id="parallel-openings-help" className="hint">
          Las declaraciones de apertura de la primera ronda se generan a la
          vez; desactívalo para que se generen una tras otra.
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
