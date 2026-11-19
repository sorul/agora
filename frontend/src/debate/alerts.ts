// Classifies what the debate view must tell the moderator besides the
// status bar.
//
// - `connection`: the socket is reconnecting or lost, or a command could
//   not be sent for lack of connection. Not dismissable; it disappears on
//   its own once a fresh snapshot arrives.
// - `blocking`: the debate cannot be shown at all (unknown debate). Not
//   dismissable.
// - `notice`: a rejected command (`command.rejected` with its Spanish
//   message, or a legacy `error`: `not_running`, `stale_command`,
//   `budget_below_committed`, ...). Dismissable, and cleared by the next
//   status change or snapshot (see the reducer).
//
// Terminal debate states (`paused`, `stopped`, `failed`, `interrupted`)
// and `awaiting_verification` (its `verification_failed` error event
// included) are not alerts: the status bar derives them from the debate status and
// always explains them.

import type { DebateState } from './debateReducer.ts'
import {
  type ConnectionState,
  MAX_RECONNECT_ATTEMPTS,
  COMMAND_NOT_SENT_CODE,
  DECISION_NOT_SENT_CODE,
  STOP_NOT_SENT_CODE,
} from './useDebateSocket.ts'

export type AlertKind = 'connection' | 'blocking' | 'notice'

export interface DebateAlert {
  kind: AlertKind
  message: string
  dismissable: boolean
  // Offer a manual reconnect.
  canRetry: boolean
}

interface AlertInput {
  error: DebateState['error']
  connection: ConnectionState
  reconnectAttempt: number
}

const CONNECTION_ERRORS: ReadonlySet<string> = new Set([
  COMMAND_NOT_SENT_CODE,
  STOP_NOT_SENT_CODE,
  DECISION_NOT_SENT_CODE,
])
// Explained by the status bar and the round panel instead.
const STATE_ERRORS: ReadonlySet<string> = new Set(['verification_failed'])
const BLOCKING_ERRORS: ReadonlySet<string> = new Set(['debate_not_found'])

export function debateAlerts({
  error,
  connection,
  reconnectAttempt,
}: AlertInput): DebateAlert[] {
  const alerts: DebateAlert[] = []
  if (connection === 'reconnecting') {
    alerts.push({
      kind: 'connection',
      message:
        'Se perdió la conexión con el servidor. Reconectando ' +
        `(intento ${reconnectAttempt} de ${MAX_RECONNECT_ATTEMPTS})…`,
      dismissable: false,
      canRetry: false,
    })
  } else if (connection === 'lost') {
    alerts.push({
      kind: 'connection',
      message: 'No se pudo recuperar la conexión con el servidor.',
      dismissable: false,
      canRetry: true,
    })
  }
  if (error !== null && !STATE_ERRORS.has(error.code)) {
    const kind: AlertKind = CONNECTION_ERRORS.has(error.code)
      ? 'connection'
      : BLOCKING_ERRORS.has(error.code)
        ? 'blocking'
        : 'notice'
    alerts.push({
      kind,
      message: error.message,
      dismissable: kind === 'notice',
      canRetry: false,
    })
  }
  return alerts
}
