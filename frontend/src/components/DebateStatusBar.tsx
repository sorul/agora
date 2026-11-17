import { formatEur } from '../api/format.ts'
import type { Costs, DebateStatus } from '../api/types.ts'
import {
  STATUS_EXPLANATIONS,
  STATUS_LABELS,
  reasonLabel,
} from '../debate/labels.ts'

interface DebateStatusBarProps {
  status: DebateStatus
  reason: string | null
  message: string | null
  currentRound: number | null
  totalRounds: number
  costs: Costs | null
}

// Statuses whose outcome is always explained to the moderator.
const EXPLAINED: DebateStatus[] = ['paused', 'stopped', 'failed', 'interrupted']

// Confirmed cost first; the estimated part is labelled, never merged in.
function costText(costs: Costs): string {
  const estimated =
    Number(costs.estimated_eur) > 0
      ? ` (estimado: ${formatEur(costs.estimated_eur)})`
      : ''
  return `${formatEur(costs.actual_eur)}${estimated} / ${formatEur(costs.max_cost_eur)}`
}

export function DebateStatusBar({
  status,
  reason,
  message,
  currentRound,
  totalRounds,
  costs,
}: DebateStatusBarProps) {
  const explanation = EXPLAINED.includes(status)
    ? (message ?? reasonLabel(reason) ?? STATUS_EXPLANATIONS[status] ?? null)
    : null
  return (
    <section className="status-bar" aria-label="Estado del debate">
      <dl>
        <div>
          <dt>Estado</dt>
          <dd className={`status status-${status}`}>{STATUS_LABELS[status]}</dd>
        </div>
        <div>
          <dt>Ronda actual</dt>
          <dd>
            {currentRound === null ? '—' : `${currentRound} de ${totalRounds}`}
          </dd>
        </div>
        <div>
          <dt>Coste acumulado / presupuesto</dt>
          <dd>{costs === null ? '—' : costText(costs)}</dd>
        </div>
      </dl>
      {costs?.has_incomplete && (
        <p className="cost-note">
          Incluye llamadas interrumpidas con coste estimado
        </p>
      )}
      {explanation && (
        <p className="status-reason" role="status">
          {explanation}
        </p>
      )}
    </section>
  )
}
