import { useId, useState } from 'react'
import { formatEur } from '../api/format.ts'
import type { VerificationAttempt } from '../api/types.ts'
import {
  ATTEMPT_STATUS_LABELS,
  CLAIM_KIND_LABELS,
  EVIDENCE_RELATION_LABELS,
  FACT_CHECK_NOTE,
  NO_VERDICT_LABEL,
  RESOLUTION_LABELS,
  UNCERTAINTY_LABELS,
  VERIFICATION_STATUS_LABELS,
  findingFlagLabel,
  roundVerificationLabel,
  sourceDateText,
  verificationErrorLabel,
} from '../debate/labels.ts'
import {
  type EvidenceView,
  type FindingView,
  type RoundVerificationView,
  findingAnchor,
  interventionAnchor,
} from '../debate/views.ts'
import { PartyBadge } from './PartyBadge.tsx'

// Moderator controls of a round whose verification failed.
export interface VerificationDecisionControls {
  // A decision was sent and the server has not answered yet.
  pending: boolean
  onRetry: () => void
  onSkip: () => void
}

interface RoundVerificationPanelProps {
  view: RoundVerificationView
  // Only for the round awaiting the moderator's decision.
  decision?: VerificationDecisionControls
}

// Statuses whose stored error explains the outcome.
const EXPLAINED = new Set(['failed', 'paused', 'skipped'])

// Independent fact-check of one round. It reports claims one by one and
// never aggregates them per party: no scores, counts or rankings.
// Verdict colors are fixed status colors, never party colors, and always
// come with their text label.
export function RoundVerificationPanel({
  view,
  decision,
}: RoundVerificationPanelProps) {
  const titleId = useId()
  const reason = EXPLAINED.has(view.status)
    ? verificationErrorLabel(view.error)
    : null
  return (
    <section
      className="verification"
      aria-labelledby={titleId}
      aria-busy={view.status === 'pending'}
    >
      <header>
        <h3 id={titleId}>
          {`Verificación independiente · Ronda ${view.roundNumber}`}
        </h3>
        <span className={`round-check round-check-${view.status}`}>
          {roundVerificationLabel(view.status, view.mode)}
        </span>
      </header>
      {reason !== null && (
        <p className="verification-reason">
          {view.status === 'skipped' ? `Motivo del fallo: ${reason}` : reason}
        </p>
      )}
      {view.attempt !== null && view.attempts.length > 0 && (
        <Attempts current={view.attempt} items={view.attempts} />
      )}
      {decision !== undefined && (
        <Decision roundNumber={view.roundNumber} controls={decision} />
      )}
      {view.status !== 'not_applicable' && (
        <p className="hint">{FACT_CHECK_NOTE}</p>
      )}
      {view.status === 'completed' && view.findings.length === 0 && (
        <p className="hint">
          No se han identificado afirmaciones en esta ronda.
        </p>
      )}
      {view.findings.length > 0 && (
        <ul className="findings" aria-label="Afirmaciones evaluadas">
          {view.findings.map((item) => (
            <Finding key={item.id} item={item} />
          ))}
        </ul>
      )}
    </section>
  )
}

function Finding({ item }: { item: FindingView }) {
  const status = item.status ?? 'none'
  return (
    <li className="finding" id={findingAnchor(item.id)}>
      <div className="finding-head">
        {item.ref !== null && <span className="finding-ref">{item.ref}</span>}
        <PartyBadge
          name={item.party.name}
          acronym={item.party.acronym}
          color={item.party.color}
        />
        <span className="claim-kind">{CLAIM_KIND_LABELS[item.kind]}</span>
        <span className={`verdict verdict-${status}`}>
          {item.status === null
            ? NO_VERDICT_LABEL
            : VERIFICATION_STATUS_LABELS[item.status]}
        </span>
        {item.status === 'contradicted' && (
          <span className={`resolution resolution-${item.resolution}`}>
            {RESOLUTION_LABELS[item.resolution]}
          </span>
        )}
      </div>
      {item.flags.length > 0 && (
        <ul className="finding-flags" aria-label="Avisos temporales">
          {item.flags.map((flag) => (
            <li key={flag}>{findingFlagLabel(flag)}</li>
          ))}
        </ul>
      )}
      <blockquote className="claim-quote">{`«${item.quote}»`}</blockquote>
      {item.normalized !== null && (
        <p className="claim-text">
          <span className="meta">Afirmación evaluada: </span>
          <span>{item.normalized}</span>
        </p>
      )}
      {item.targetParty !== null && (
        <p className="claim-target">
          <span className="meta">Sobre la posición de </span>
          <PartyBadge
            name={item.targetParty.name}
            acronym={item.targetParty.acronym}
            color={item.targetParty.color}
          />
        </p>
      )}
      {item.explanation !== null && (
        <p className="claim-explanation">{item.explanation}</p>
      )}
      <p className="meta finding-meta">
        {item.uncertainty !== null && (
          <span>{`Incertidumbre: ${UNCERTAINTY_LABELS[item.uncertainty]}`}</span>
        )}
        {item.fromCache && <span>resultado reutilizado (caché)</span>}
        <a href={`#${interventionAnchor(item.interventionId)}`}>
          Ver intervención
        </a>
        {item.status === 'contradicted' && item.resolvedBy !== null && (
          <a href={`#${interventionAnchor(item.resolvedBy)}`}>
            {item.resolution === 'corrected'
              ? 'Ver rectificación'
              : 'Ver reconocimiento'}
          </a>
        )}
      </p>
      {item.evidence.length > 0 && <Evidence items={item.evidence} />}
    </li>
  )
}

function Evidence({ items }: { items: EvidenceView[] }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  return (
    <div className="finding-evidence">
      <button
        type="button"
        className="link"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
      >
        {open ? 'Ocultar evidencia' : `Ver evidencia (${items.length})`}
      </button>
      {open && (
        <ol id={listId} aria-label="Evidencia">
          {items.map((e) => (
            <li key={`${e.marker}:${e.chunkId}`}>
              <span className="source">{`[${e.marker}] ${e.filename}`}</span>
              {e.party !== null && (
                <PartyBadge
                  name={e.party.name}
                  acronym={e.party.acronym}
                  color={e.party.color}
                />
              )}
              <span className={`relation relation-${e.relation}`}>
                {EVIDENCE_RELATION_LABELS[e.relation]}
              </span>
              <span className="meta evidence-date">
                {sourceDateText(e.publicationDate, e.documentVersion)}
              </span>
              <blockquote className="passage-text">{e.excerpt}</blockquote>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

function Attempts({
  current,
  items,
}: {
  current: number
  items: VerificationAttempt[]
}) {
  return (
    <div className="attempts">
      <p className="meta">{`Intento actual: ${current}`}</p>
      <ol aria-label="Historial de intentos">
        {items.map((a) => {
          const reason = verificationErrorLabel(a.error)
          const parts = [
            `Intento ${a.attempt}`,
            ATTEMPT_STATUS_LABELS[a.status],
            reason,
            a.cost_eur === null ? 'coste desconocido' : formatEur(a.cost_eur),
          ]
          return (
            <li key={a.attempt}>
              {parts.filter((p): p is string => p !== null).join(' · ')}
            </li>
          )
        })}
      </ol>
    </div>
  )
}

function Decision({
  roundNumber,
  controls,
}: {
  roundNumber: number
  controls: VerificationDecisionControls
}) {
  const [confirming, setConfirming] = useState(false)
  const noteId = useId()
  const { pending } = controls
  return (
    <div
      className="verification-decision"
      role="group"
      aria-label="Decisión del moderador"
    >
      <p>
        {'La verificación de esta ronda no se completó. El debate no ' +
          'continuará hasta que decidas.'}
      </p>
      {confirming ? (
        <>
          <p id={noteId} className="hint">
            {`La ronda ${roundNumber} quedará marcada como no verificada y ` +
              'el debate continuará.'}
          </p>
          <div className="decision-actions">
            <button
              type="button"
              aria-describedby={noteId}
              disabled={pending}
              onClick={() => {
                setConfirming(false)
                controls.onSkip()
              }}
            >
              Confirmar: continuar sin verificar
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => setConfirming(false)}
            >
              Cancelar
            </button>
          </div>
        </>
      ) : (
        <div className="decision-actions">
          <button type="button" disabled={pending} onClick={controls.onRetry}>
            Reintentar verificación
          </button>
          <button
            type="button"
            className="secondary"
            disabled={pending}
            onClick={() => setConfirming(true)}
          >
            Continuar sin verificar
          </button>
        </div>
      )}
      {pending && (
        <p className="hint" role="status">
          Enviando la decisión…
        </p>
      )}
    </div>
  )
}
