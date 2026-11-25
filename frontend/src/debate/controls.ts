// Which moderator actions the current status allows, mirroring the
// server rules (`agora.debate.lifecycle` and the command service). The
// server stays authoritative: a stale or invalid command is still
// rejected there.
//
// - pause: only `running` (pausing / paused would be an accepted no-op).
// - end round: `running` and `paused` (a paused round is closed at once and
//   the debate stays paused; running cuts the turn in progress).
// - resume: `paused` (any reason; the budget is re-checked by the server)
//   and `interrupted` unless the reason contains `checkpoint_mismatch`.
// - stop, messages and topic changes: every non-terminal status except
//   `created`.
// - budget: every non-terminal status, `created` included.
// - retry / skip verification stay in the round panel
//   (`awaiting_verification`).

import { formatEur } from '../api/format.ts'
import type { DebateStatus } from '../api/types.ts'
import type { CommandType } from './protocol.ts'

export interface ModeratorAvailability {
  pause: boolean
  endRound: boolean
  resume: boolean
  stop: boolean
  message: boolean
  topic: boolean
  budget: boolean
}

const TERMINAL: ReadonlySet<DebateStatus> = new Set([
  'stopped',
  'finished',
  'failed',
])

export function isTerminal(status: DebateStatus): boolean {
  return TERMINAL.has(status)
}

export function moderatorAvailability(
  status: DebateStatus,
  reason: string | null,
): ModeratorAvailability {
  const live = !TERMINAL.has(status) && status !== 'created'
  return {
    pause: status === 'running',
    endRound: status === 'running' || status === 'paused',
    resume:
      status === 'paused' ||
      (status === 'interrupted' &&
        !(reason ?? '').includes('checkpoint_mismatch')),
    stop: live,
    message: live,
    topic: live,
    budget: !TERMINAL.has(status),
  }
}

// Pending commands grouped by the control that sent them.
export interface PendingControls {
  // A lifecycle command (start, pause, resume, end round, stop) waiting for its ack:
  // the other lifecycle buttons wait too.
  lifecycle: CommandType | null
  message: boolean
  topic: boolean
  budget: boolean
  decision: boolean
}

const LIFECYCLE: ReadonlySet<CommandType> = new Set([
  'start',
  'pause',
  'resume',
  'end_round',
  'stop',
])

export function pendingControls(
  pending: Record<string, CommandType>,
): PendingControls {
  const types = Object.values(pending)
  return {
    lifecycle: types.find((type) => LIFECYCLE.has(type)) ?? null,
    message: types.includes('moderator_message'),
    topic: types.includes('change_topic'),
    budget: types.includes('set_budget'),
    decision:
      types.includes('retry_verification') ||
      types.includes('skip_verification'),
  }
}

export type BudgetValidation =
  | { ok: true; value: number }
  | { ok: false; message: string }

const AMOUNT = /^\d+(?:\.(\d+))?$/
// Server precision: a ten-thousandth of a euro.
const BUDGET_DECIMALS = 4

// `0.4000` → `0.4`, `2.0` → `2`.
function withoutTrailingZeros(amount: string): string {
  return amount.includes('.')
    ? amount.replace(/0+$/, '').replace(/\.$/, '')
    : amount
}

function tenThousandths(amount: string): number {
  return Math.round(Number(amount) * 10 ** BUDGET_DECIMALS)
}

// Mirrors `agora.debate.budget.parse_budget` (including the server cap
// `AGORA_MAX_BUDGET_EUR`, `capEur`; left to the server when unknown) plus
// the committed check (`committedEur`: `costs.committed_eur`, which counts
// the reservations of calls in flight).
export function validateBudgetInput(
  raw: string,
  committedEur: string,
  capEur: string | null = null,
): BudgetValidation {
  const text = raw.trim().replace(',', '.')
  const match = AMOUNT.exec(text)
  if (match === null) {
    return {
      ok: false,
      message: 'Introduce un importe en euros, por ejemplo 2,50.',
    }
  }
  if ((match[1] ?? '').length > BUDGET_DECIMALS) {
    return { ok: false, message: 'Usa como máximo 4 decimales.' }
  }
  const value = Number(text)
  if (tenThousandths(text) <= 0) {
    return { ok: false, message: 'El presupuesto debe ser mayor que 0 €.' }
  }
  if (capEur !== null && tenThousandths(text) > tenThousandths(capEur)) {
    return {
      ok: false,
      message:
        'El presupuesto no puede superar el máximo permitido por el ' +
        `servidor (${formatEur(withoutTrailingZeros(capEur))}).`,
    }
  }
  if (tenThousandths(text) < tenThousandths(committedEur)) {
    return {
      ok: false,
      message:
        'El presupuesto no puede ser inferior a lo ya comprometido ' +
        `(${formatEur(withoutTrailingZeros(committedEur))}).`,
    }
  }
  return { ok: true, value }
}
