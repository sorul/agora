import { formatEur } from '../api/format.ts'
import type { Costs, DebateStatus, Party } from '../api/types.ts'
import {
  STATUS_EXPLANATIONS,
  STATUS_LABELS,
  reasonLabel,
  resumeHint,
} from '../debate/labels.ts'
import type { PartyView } from '../debate/views.ts'
import { PartyBadge } from './PartyBadge.tsx'

interface DebateStatusBarProps {
  status: DebateStatus
  reason: string | null
  message: string | null
  currentRound: number | null
  costs: Costs | null
  participants?: Party[]
  // Shown only when the moderator changed it (it differs from the
  // question).
  currentTopic?: string | null
  // The party streaming right now.
  speaking?: PartyView | null
  // Label (or id) of the model every speaker uses.
  model?: string | null
  // Whether the debate may search the web; `null` hides it.
  webSearch?: boolean | null
}

// Statuses whose outcome is always explained to the moderator.
const EXPLAINED: DebateStatus[] = [
  'pausing',
  'paused',
  'stopped',
  'failed',
  'interrupted',
  'awaiting_verification',
]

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
  costs,
  participants = [],
  currentTopic = null,
  speaking = null,
  model = null,
  webSearch = null,
}: DebateStatusBarProps) {
  // `pausing` carries the pause reason; its own explanation says more.
  const explanation = !EXPLAINED.includes(status)
    ? null
    : status === 'pausing'
      ? (STATUS_EXPLANATIONS.pausing ?? null)
      : (message ?? reasonLabel(reason) ?? STATUS_EXPLANATIONS[status] ?? null)
  const hint = resumeHint(status, reason)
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
            {currentRound === null ? '—' : String(currentRound)}
          </dd>
        </div>
        <div>
          <dt>Coste acumulado / presupuesto</dt>
          <dd>{costs === null ? '—' : costText(costs)}</dd>
        </div>
        {costs !== null && (
          <div>
            <dt>Presupuesto restante</dt>
            <dd>{formatEur(costs.remaining_eur)}</dd>
          </div>
        )}
        {model !== null && (
          <div>
            <dt>Modelo</dt>
            <dd>{model}</dd>
          </div>
        )}
        {webSearch !== null && (
          <div className="web-search-state">
            <dt className="visually-hidden">Búsqueda web</dt>
            <dd>{`Búsqueda web: ${webSearch ? 'activada' : 'desactivada'}`}</dd>
          </div>
        )}
        {speaking !== null && (
          <div>
            <dt>Interviene</dt>
            <dd>
              <PartyBadge
                name={speaking.name}
                acronym={speaking.acronym}
                color={speaking.color}
              />
            </dd>
          </div>
        )}
        {currentTopic !== null && (
          <div className="current-topic">
            <dt>Tema actual</dt>
            <dd>{currentTopic}</dd>
          </div>
        )}
        {participants.length > 0 && (
          <div>
            <dt>Participantes</dt>
            <dd>
              <ul className="party-badges" aria-label="Partidos participantes">
                {participants.map((party) => (
                  <li key={party.id}>
                    <PartyBadge
                      name={party.name}
                      acronym={party.acronym}
                      color={party.color}
                    />
                  </li>
                ))}
              </ul>
            </dd>
          </div>
        )}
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
      {hint !== null && <p className="hint">{hint}</p>}
    </section>
  )
}
