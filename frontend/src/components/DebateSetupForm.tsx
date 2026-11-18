import { type FormEvent, useState } from 'react'
import { parseEurInput } from '../api/format.ts'
import type {
  DebateCreateInput,
  DebateDefaults,
  GroundingMode,
  Party,
} from '../api/types.ts'
import { GROUNDING_MODE_LABELS } from '../debate/labels.ts'
import { PartySelector } from './PartySelector.tsx'
import { SimulationNotice } from './SimulationNotice.tsx'

interface DebateSetupFormProps {
  parties: Party[]
  defaults: DebateDefaults
  submitting: boolean
  serverErrors: string[]
  onSubmit: (input: DebateCreateInput) => void
}

interface Limits {
  rounds: string
  maxInterventions: string
  maxWords: string
  maxCost: string
}

type Errors = Partial<Record<'question' | 'parties' | 'limits', string>>

const LIMIT_FIELDS: { key: keyof Limits; label: string; min: number }[] = [
  { key: 'rounds', label: 'Rondas', min: 1 },
  {
    key: 'maxInterventions',
    label: 'Máximo de intervenciones por ronda',
    min: 1,
  },
  { key: 'maxWords', label: 'Máximo de palabras por intervención', min: 20 },
]

function isInteger(value: string, min: number, max = Infinity): boolean {
  const n = Number(value)
  return Number.isInteger(n) && n >= min && n <= max
}

function validate(
  question: string,
  partyIds: string[],
  limits: Limits,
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
    isInteger(limits.rounds, 1) &&
    isInteger(limits.maxInterventions, 1) &&
    isInteger(limits.maxWords, 20, 2000) &&
    Number.isFinite(cost) &&
    cost > 0
  if (!valid) {
    errors.limits =
      'Revisa los límites: rondas e intervenciones deben ser enteros ' +
      'positivos, las palabras entre 20 y 2000 y el presupuesto mayor que 0.'
  }
  return errors
}

export function DebateSetupForm({
  parties,
  defaults,
  submitting,
  serverErrors,
  onSubmit,
}: DebateSetupFormProps) {
  const [question, setQuestion] = useState('')
  const [partyIds, setPartyIds] = useState<string[]>([])
  const [limits, setLimits] = useState<Limits>({
    rounds: String(defaults.rounds),
    maxInterventions: String(defaults.max_interventions_per_round),
    maxWords: String(defaults.max_words_per_intervention),
    maxCost: defaults.max_cost_eur,
  })
  const [mode, setMode] = useState<GroundingMode>(defaults.grounding_mode)
  // Older servers omit it; the backend default is on.
  const [factCheck, setFactCheck] = useState(
    defaults.fact_check_enabled ?? true,
  )
  const [errors, setErrors] = useState<Errors>({})

  const toggleParty = (id: string) =>
    setPartyIds((current) =>
      current.includes(id)
        ? current.filter((p) => p !== id)
        : [...current, id],
    )

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const found = validate(question, partyIds, limits)
    setErrors(found)
    if (Object.keys(found).length > 0) {
      return
    }
    onSubmit({
      question: question.trim(),
      party_ids: partyIds,
      config: {
        rounds: Number(limits.rounds),
        max_interventions_per_round: Number(limits.maxInterventions),
        max_words_per_intervention: Number(limits.maxWords),
        max_cost_eur: parseEurInput(limits.maxCost),
        grounding_mode: mode,
        // Only documentary debates are fact-checked.
        ...(mode === 'documentary' ? { fact_check_enabled: factCheck } : {}),
      },
    })
  }

  return (
    <form className="setup" onSubmit={handleSubmit} noValidate>
      <SimulationNotice mode={mode} factCheck={factCheck} />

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
        <legend>Modo del debate</legend>
        <div className="mode-options">
          {defaults.grounding_modes.map((value) => (
            <label key={value}>
              <input
                type="radio"
                name="grounding-mode"
                value={value}
                checked={mode === value}
                onChange={() => setMode(value)}
              />{' '}
              {GROUNDING_MODE_LABELS[value]}
            </label>
          ))}
        </div>
        {mode === 'documentary' && (
          <>
            <p className="hint">
              Las intervenciones se apoyan en los documentos locales
              indexados.
            </p>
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
              Solo en modo documental: tras cada ronda, un verificador
              independiente evalúa las afirmaciones únicamente con los
              documentos disponibles.
            </p>
          </>
        )}
      </fieldset>

      <fieldset className="field limits">
        <legend>Límites</legend>
        {LIMIT_FIELDS.map(({ key, label, min }) => (
          <div key={key}>
            <label htmlFor={key}>{label}</label>
            <input
              id={key}
              type="number"
              min={min}
              step={1}
              value={limits[key]}
              onChange={(e) =>
                setLimits({ ...limits, [key]: e.target.value })
              }
            />
          </div>
        ))}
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
