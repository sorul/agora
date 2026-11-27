import { useEffect, useId, useState } from 'react'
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
  type ExternalEvidenceView,
  type FindingView,
  type RoundVerificationView,
  findingAnchor,
  interventionAnchor,
} from '../debate/views.ts'
import { ExternalSourceSummary } from './ExternalCitationList.tsx'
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

// Verdict groups in review order: what a reader wants to check first
// (contradictions, then what could not be backed up) comes first.
const GROUP_ORDER: readonly FindingView['status'][] = [
  'contradicted',
  'insufficient_evidence',
  'not_verifiable',
  null,
  'supported',
]

// Opens a collapsed block when the URL hash points at one of its findings
// (the `[V-…]` chips in interventions link to them) and scrolls there.
function useRevealOnHash(ids: readonly string[], reveal: () => void) {
  const key = ids.map(findingAnchor).join(' ')
  useEffect(() => {
    const anchors = key.split(' ')
    const check = () => {
      const target = window.location.hash.slice(1)
      if (target === '' || !anchors.includes(target)) {
        return
      }
      reveal()
      requestAnimationFrame(() =>
        document.getElementById(target)?.scrollIntoView?.(),
      )
    }
    check()
    window.addEventListener('hashchange', check)
    return () => window.removeEventListener('hashchange', check)
  }, [key, reveal])
}

// Independent fact-check of one round. Collapsed by default: the header
// stays visible, the details open on demand. It reports claims one by one
// and never aggregates them per party: no scores or rankings. The counts
// in the verdict groups only tell the reader where to look. Verdict colors
// are fixed status colors, never party colors, and always come with their
// text label.
export function RoundVerificationPanel({
  view,
  decision,
}: RoundVerificationPanelProps) {
  const titleId = useId()
  const [open, setOpen] = useState(false)
  // A pending moderator decision must never be hidden.
  const forced = decision !== undefined
  const reveal = () => setOpen(true)
  useRevealOnHash(
    view.findings.map((f) => f.id),
    reveal,
  )
  const reason = EXPLAINED.has(view.status)
    ? verificationErrorLabel(view.error)
    : null
  return (
    <section
      className="verification"
      aria-labelledby={titleId}
      aria-busy={view.status === 'pending'}
    >
      <details
        open={forced || open}
        onToggle={(e) => setOpen(e.currentTarget.open)}
      >
        <summary
          onClick={(e) => {
            if (forced) {
              e.preventDefault()
            }
          }}
        >
          <h3 id={titleId}>
            {`Verificación independiente · Ronda ${view.roundNumber}`}
          </h3>
          <span className={`round-check round-check-${view.status}`}>
            {roundVerificationLabel(view.status)}
          </span>
        </summary>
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
        {GROUP_ORDER.map((status) => {
          const items = view.findings.filter((f) => f.status === status)
          return items.length === 0 ? null : (
            <FindingGroup key={status ?? 'none'} status={status} items={items} />
          )
        })}
      </details>
    </section>
  )
}

// Findings of one verdict, collapsed until the reader asks for them.
function FindingGroup({
  status,
  items,
}: {
  status: FindingView['status']
  items: FindingView[]
}) {
  const [open, setOpen] = useState(false)
  useRevealOnHash(
    items.map((f) => f.id),
    () => setOpen(true),
  )
  const label =
    status === null ? NO_VERDICT_LABEL : VERIFICATION_STATUS_LABELS[status]
  return (
    <details
      className="finding-group"
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>
        <span className={`verdict verdict-${status ?? 'none'}`}>
          {`${label} (${items.length})`}
        </span>
      </summary>
      <ul className="findings" aria-label={`Afirmaciones: ${label}`}>
        {items.map((item) => (
          <Finding key={item.id} item={item} />
        ))}
      </ul>
    </details>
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
      {item.evidence.length + item.externalEvidence.length > 0 && (
        <Evidence items={item.evidence} external={item.externalEvidence} />
      )}
    </li>
  )
}

// Local passages first, then the web sources, each labelled by origin.
function Evidence({
  items,
  external,
}: {
  items: EvidenceView[]
  external: ExternalEvidenceView[]
}) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  const count = items.length + external.length
  return (
    <div className="finding-evidence">
      <button
        type="button"
        className="link"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
      >
        {open ? 'Ocultar evidencia' : `Ver evidencia (${count})`}
      </button>
      {open && (
        <ol id={listId} aria-label="Evidencia">
          {items.map((e) => (
            <li key={`${e.marker}:${e.chunkId}`}>
              <span className="origin origin-local">Documento local</span>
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
          {external.map((e) => (
            <li key={`${e.marker}:${e.sourceId}`}>
              <span className="origin origin-external">Fuente externa</span>
              <span className="external-marker">{`[${e.marker}]`}</span>{' '}
              <ExternalSourceSummary
                url={e.url}
                title={e.title}
                publisher={e.publisher}
                publishedDate={e.publishedDate}
                retrievedAt={e.retrievedAt}
                sourceKind={e.sourceKind}
              />
              <span className={`relation relation-${e.relation}`}>
                {EVIDENCE_RELATION_LABELS[e.relation]}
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
