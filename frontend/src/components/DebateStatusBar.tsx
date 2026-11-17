import { formatEur } from '../api/format.ts'
import type { Costs, DebateStatus } from '../api/types.ts'
import { STATUS_LABELS, reasonLabel } from '../debate/labels.ts'

interface DebateStatusBarProps {
  status: DebateStatus
  reason: string | null
  message: string | null
  currentRound: number | null
  totalRounds: number
  costs: Costs | null
}

// Statuses whose reason is worth explaining to the moderator.
const EXPLAINED: DebateStatus[] = ['paused', 'stopped', 'failed']

export function DebateStatusBar({
  status,
  reason,
  message,
  currentRound,
  totalRounds,
  costs,
}: DebateStatusBarProps) {
  const explanation = EXPLAINED.includes(status)
    ? (message ?? reasonLabel(reason))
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
          <dd>
            {costs === null
              ? '—'
              : `${formatEur(costs.total_eur)} / ${formatEur(costs.max_cost_eur)}`}
          </dd>
        </div>
      </dl>
      {explanation && (
        <p className="status-reason" role="status">
          {explanation}
        </p>
      )}
    </section>
  )
}
