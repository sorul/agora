import { useId, useState } from 'react'
import {
  CLAIM_KIND_LABELS,
  EVIDENCE_RELATION_LABELS,
  FACT_CHECK_NOTE,
  NO_VERDICT_LABEL,
  UNCERTAINTY_LABELS,
  VERIFICATION_STATUS_LABELS,
  roundVerificationLabel,
  verificationErrorLabel,
} from '../debate/labels.ts'
import {
  type EvidenceView,
  type FindingView,
  type RoundVerificationView,
  interventionAnchor,
} from '../debate/views.ts'
import { PartyBadge } from './PartyBadge.tsx'

interface RoundVerificationPanelProps {
  view: RoundVerificationView
}

// Independent fact-check of one round. It reports claims one by one and
// never aggregates them per party: no scores, counts or rankings.
// Verdict colors are fixed status colors, never party colors, and always
// come with their text label.
export function RoundVerificationPanel({ view }: RoundVerificationPanelProps) {
  const titleId = useId()
  const reason =
    view.status === 'failed' ? verificationErrorLabel(view.error) : null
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
      {reason !== null && <p className="verification-reason">{reason}</p>}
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
    <li className="finding">
      <div className="finding-head">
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
      </div>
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
              <blockquote className="passage-text">{e.excerpt}</blockquote>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
