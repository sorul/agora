import { type FormEvent, useId, useState } from 'react'
import { formatEur } from '../api/format.ts'
import type { ModeratorMessageKind, Party } from '../api/types.ts'
import {
  type ModeratorAvailability,
  type PendingControls,
  validateBudgetInput,
} from '../debate/controls.ts'
import type { CommandOutcome } from '../debate/debateReducer.ts'
import { COMMAND_LABELS, MESSAGE_KIND_LABELS } from '../debate/labels.ts'
import type {
  CommandType,
  ModeratorMessagePayload,
} from '../debate/protocol.ts'
import { NEUTRAL_PARTY_COLOR, partyColorVars } from '../ui/partyColor.ts'

export interface BudgetFigures {
  maxCostEur: string
  // Ledger total, or more while calls are in flight (reservations).
  committedEur: string
  remainingEur: string
  // Server cap on any budget; `null` when the server does not expose it.
  capEur?: string | null
}

// Senders return the command id, or `null` when it could not be sent.
interface ModeratorControlsProps {
  availability: ModeratorAvailability
  pending: PendingControls
  participants: Party[]
  budget: BudgetFigures | null
  lastCommand: CommandOutcome | null
  onPause: () => void
  onResume: () => void
  onEndRound: () => void
  onStop: () => void
  onMessage: (payload: ModeratorMessagePayload) => string | null
  onChangeTopic: (topic: string) => string | null
  onSetBudget: (maxCostEur: number) => string | null
  // Directed questions still waiting for their answer.
  pendingQuestions?: number
  // Paused by the automatic pause: «Reanudar» stands out.
  autoPaused?: boolean
  // A closed round is being verified: «Terminar ronda» stays pressed.
  verifying?: boolean
}

const TEXT_MAX_LENGTH = 2000
const MESSAGE_KINDS: ModeratorMessageKind[] = [
  'question',
  'clarification',
  'challenge',
  'instruction',
]

// What the status line announces: the command waiting for its ack, else
// the outcome of the latest one (rejections are alerts instead).
function feedback(
  pending: PendingControls,
  lastCommand: CommandOutcome | null,
): string {
  const waiting: CommandType | null =
    pending.lifecycle ??
    (pending.message
      ? 'moderator_message'
      : pending.topic
        ? 'change_topic'
        : pending.budget
          ? 'set_budget'
          : null)
  if (waiting !== null) {
    return (
      `Enviando «${COMMAND_LABELS[waiting]}»… esperando confirmación ` +
      'del servidor.'
    )
  }
  if (lastCommand !== null && lastCommand.outcome !== 'rejected') {
    return lastCommand.message
  }
  return ''
}

// Keeps a form's input until the server accepts the command it sent;
// adjusted while rendering, so no effect is needed.
function useSentCommand(lastCommand: CommandOutcome | null, clear: () => void) {
  const [sentId, setSentId] = useState<string | null>(null)
  if (sentId !== null && lastCommand?.commandId === sentId) {
    setSentId(null)
    if (lastCommand.outcome === 'accepted') clear()
  }
  return setSentId
}

export function ModeratorControls({
  availability,
  pending,
  participants,
  budget,
  lastCommand,
  onPause,
  onResume,
  onEndRound,
  onStop,
  onMessage,
  onChangeTopic,
  onSetBudget,
  pendingQuestions = 0,
  autoPaused = false,
  verifying = false,
}: ModeratorControlsProps) {
  return (
    <section className="moderator-controls" aria-label="Controles del moderador">
      <h3>Moderación</h3>
      <Lifecycle
        availability={availability}
        busy={pending.lifecycle !== null}
        autoPaused={autoPaused}
        verifying={verifying}
        onPause={onPause}
        onResume={onResume}
        onEndRound={onEndRound}
        onStop={onStop}
      />
      <p className="command-feedback" role="status">
        {feedback(pending, lastCommand)}
      </p>
      {pendingQuestions > 0 && (
        <p className="pending-questions">
          {`Preguntas pendientes: ${pendingQuestions}`}
        </p>
      )}
      <MessageForm
        enabled={availability.message}
        pending={pending.message}
        participants={participants}
        lastCommand={lastCommand}
        onMessage={onMessage}
      />
      <TopicForm
        enabled={availability.topic}
        pending={pending.topic}
        lastCommand={lastCommand}
        onChangeTopic={onChangeTopic}
      />
      <BudgetForm
        enabled={availability.budget}
        pending={pending.budget}
        budget={budget}
        lastCommand={lastCommand}
        onSetBudget={onSetBudget}
      />
    </section>
  )
}

function Lifecycle({
  availability,
  busy,
  autoPaused,
  verifying,
  onPause,
  onResume,
  onEndRound,
  onStop,
}: {
  availability: ModeratorAvailability
  busy: boolean
  autoPaused: boolean
  verifying: boolean
  onPause: () => void
  onResume: () => void
  onEndRound: () => void
  onStop: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  const noteId = useId()
  if (confirming && availability.stop) {
    return (
      <div className="lifecycle" role="group" aria-label="Detener el debate">
        <p id={noteId}>
          El debate terminará definitivamente y no se podrá reanudar. Para
          continuar más tarde, usa «Pausar».
        </p>
        <button
          type="button"
          className="stop"
          aria-describedby={noteId}
          disabled={busy}
          onClick={() => {
            setConfirming(false)
            onStop()
          }}
        >
          Confirmar: detener debate
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => setConfirming(false)}
        >
          Cancelar
        </button>
      </div>
    )
  }
  return (
    <div className="lifecycle" role="group" aria-label="Control del debate">
      <button
        type="button"
        disabled={!availability.pause || busy}
        onClick={onPause}
      >
        Pausar
      </button>
      <button
        type="button"
        className={
          autoPaused && availability.resume ? 'resume-highlight' : undefined
        }
        disabled={!availability.resume || busy}
        onClick={onResume}
      >
        Reanudar
      </button>
      <button
        type="button"
        className={verifying ? 'pressed' : undefined}
        aria-pressed={verifying}
        title={verifying ? 'Verificando la ronda terminada…' : undefined}
        disabled={!availability.endRound || busy || verifying}
        onClick={onEndRound}
      >
        Terminar ronda
      </button>
      <button
        type="button"
        className="stop"
        disabled={!availability.stop || busy}
        onClick={() => setConfirming(true)}
      >
        Detener debate
      </button>
    </div>
  )
}

function MessageForm({
  enabled,
  pending,
  participants,
  lastCommand,
  onMessage,
}: {
  enabled: boolean
  pending: boolean
  participants: Party[]
  lastCommand: CommandOutcome | null
  onMessage: ModeratorControlsProps['onMessage']
}) {
  const [text, setText] = useState('')
  const [recipient, setRecipient] = useState('')
  const [kind, setKind] = useState<ModeratorMessageKind>('question')
  const setSentId = useSentCommand(lastCommand, () => setText(''))
  const textId = useId()
  const recipientId = useId()
  const kindId = useId()
  const addressed = participants.find((p) => p.id === recipient)

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const trimmed = text.trim()
    if (trimmed === '') return
    setSentId(
      onMessage({
        text: trimmed,
        ...(addressed === undefined ? {} : { addressed_to: addressed.id }),
        message_kind: kind,
      }),
    )
  }

  return (
    <form className="moderator-message-form" onSubmit={submit}>
      <label htmlFor={textId}>Mensaje del moderador</label>
      <textarea
        id={textId}
        rows={2}
        maxLength={TEXT_MAX_LENGTH}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <div className="message-options">
        <span>
          <label htmlFor={recipientId}>Destinatario</label>
          <select
            id={recipientId}
            value={recipient}
            onChange={(event) => setRecipient(event.target.value)}
          >
            <option value="">Todos</option>
            {participants.map((p) => (
              <option key={p.id} value={p.id}>
                {`${p.name} (@${p.acronym})`}
              </option>
            ))}
          </select>
        </span>
        <span
          className="recipient-chip"
          style={partyColorVars(addressed?.color ?? NEUTRAL_PARTY_COLOR)}
        >
          {`→ ${addressed?.name ?? 'Todos'}`}
        </span>
        <span>
          <label htmlFor={kindId}>Tipo de mensaje</label>
          <select
            id={kindId}
            value={kind}
            onChange={(event) =>
              setKind(event.target.value as ModeratorMessageKind)
            }
          >
            {MESSAGE_KINDS.map((value) => (
              <option key={value} value={value}>
                {MESSAGE_KIND_LABELS[value]}
              </option>
            ))}
          </select>
        </span>
        <button
          type="submit"
          disabled={!enabled || pending || text.trim() === ''}
        >
          Enviar mensaje
        </button>
      </div>
    </form>
  )
}

function TopicForm({
  enabled,
  pending,
  lastCommand,
  onChangeTopic,
}: {
  enabled: boolean
  pending: boolean
  lastCommand: CommandOutcome | null
  onChangeTopic: ModeratorControlsProps['onChangeTopic']
}) {
  const [topic, setTopic] = useState('')
  const setSentId = useSentCommand(lastCommand, () => setTopic(''))
  const topicId = useId()

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const trimmed = topic.trim()
    if (trimmed === '') return
    setSentId(onChangeTopic(trimmed))
  }

  return (
    <form className="topic-form" onSubmit={submit}>
      <label htmlFor={topicId}>Nuevo tema</label>
      <div className="inline-field">
        <input
          id={topicId}
          type="text"
          maxLength={TEXT_MAX_LENGTH}
          value={topic}
          onChange={(event) => setTopic(event.target.value)}
        />
        <button
          type="submit"
          disabled={!enabled || pending || topic.trim() === ''}
        >
          Cambiar tema
        </button>
      </div>
    </form>
  )
}

function BudgetForm({
  enabled,
  pending,
  budget,
  lastCommand,
  onSetBudget,
}: {
  enabled: boolean
  pending: boolean
  budget: BudgetFigures | null
  lastCommand: CommandOutcome | null
  onSetBudget: ModeratorControlsProps['onSetBudget']
}) {
  const [amount, setAmount] = useState('')
  const [error, setError] = useState<string | null>(null)
  const setSentId = useSentCommand(lastCommand, () => setAmount(''))
  const amountId = useId()
  const errorId = useId()

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const result = validateBudgetInput(
      amount,
      budget?.committedEur ?? '0',
      budget?.capEur ?? null,
    )
    if (!result.ok) {
      setError(result.message)
      return
    }
    setError(null)
    setSentId(onSetBudget(result.value))
  }

  return (
    <form className="budget-form" onSubmit={submit} noValidate>
      <div role="group" aria-label="Presupuesto">
        <dl>
          <div>
            <dt>Presupuesto máximo</dt>
            <dd>{budget === null ? '—' : formatEur(budget.maxCostEur)}</dd>
          </div>
          <div>
            <dt>Gastado (comprometido)</dt>
            <dd>{budget === null ? '—' : formatEur(budget.committedEur)}</dd>
          </div>
          <div>
            <dt>Restante</dt>
            <dd>{budget === null ? '—' : formatEur(budget.remainingEur)}</dd>
          </div>
        </dl>
      </div>
      <label htmlFor={amountId}>Nuevo presupuesto máximo (€)</label>
      <div className="inline-field">
        <input
          id={amountId}
          type="text"
          inputMode="decimal"
          value={amount}
          aria-invalid={error !== null}
          aria-describedby={error === null ? undefined : errorId}
          onChange={(event) => setAmount(event.target.value)}
        />
        <button type="submit" disabled={!enabled || pending}>
          Actualizar presupuesto
        </button>
      </div>
      {error !== null && (
        <p id={errorId} className="field-error">
          {error}
        </p>
      )}
    </form>
  )
}
