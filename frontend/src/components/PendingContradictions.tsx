import { useId, useState } from 'react'
import { RESOLUTION_LABELS } from '../debate/labels.ts'
import {
  type ContradictionView,
  type ContradictionsView,
  findingAnchor,
  interventionAnchor,
} from '../debate/views.ts'
import { PartyBadge } from './PartyBadge.tsx'

interface PendingContradictionsProps {
  view: ContradictionsView
}

// Contradicted claims of verified rounds that no later intervention has
// corrected. Listed one by one, never counted or ranked per party.
export function PendingContradictions({ view }: PendingContradictionsProps) {
  const [open, setOpen] = useState(true)
  const [showCorrected, setShowCorrected] = useState(false)
  const bodyId = useId()
  const correctedId = useId()
  return (
    <section className="contradictions" aria-label="Contradicciones pendientes">
      <h3>
        <button
          type="button"
          className="link section-toggle"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          Contradicciones pendientes
        </button>
      </h3>
      {open && (
        <div id={bodyId}>
          <p className="hint">
            Afirmaciones contradichas por los documentos en rondas
            anteriores que siguen sin rectificar.
          </p>
          {view.pending.length === 0 ? (
            <p className="hint">No hay contradicciones pendientes.</p>
          ) : (
            <ul className="contradiction-list" aria-label="Pendientes">
              {view.pending.map((item) => (
                <Item key={item.claimId} item={item} />
              ))}
            </ul>
          )}
          {view.corrected.length > 0 && (
            <>
              <button
                type="button"
                className="link"
                aria-expanded={showCorrected}
                aria-controls={correctedId}
                onClick={() => setShowCorrected(!showCorrected)}
              >
                {showCorrected ? 'Ocultar rectificadas' : 'Ver rectificadas'}
              </button>
              {showCorrected && (
                <ul
                  id={correctedId}
                  className="contradiction-list"
                  aria-label="Rectificadas"
                >
                  {view.corrected.map((item) => (
                    <Item key={item.claimId} item={item} />
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      )}
    </section>
  )
}

function Item({ item }: { item: ContradictionView }) {
  return (
    <li className="contradiction">
      <div className="finding-head">
        {item.ref !== null && <span className="finding-ref">{item.ref}</span>}
        <span className="meta">{`Ronda ${item.roundNumber}`}</span>
        <PartyBadge
          name={item.party.name}
          acronym={item.party.acronym}
          color={item.party.color}
        />
        <span className={`resolution resolution-${item.resolution}`}>
          {RESOLUTION_LABELS[item.resolution]}
        </span>
      </div>
      <blockquote className="claim-quote">{`«${item.quote}»`}</blockquote>
      <p className="meta finding-meta">
        <a href={`#${findingAnchor(item.claimId)}`}>Ver verificación</a>
        <a href={`#${interventionAnchor(item.interventionId)}`}>
          Ver intervención
        </a>
        {item.resolvedBy !== null && (
          <a href={`#${interventionAnchor(item.resolvedBy)}`}>
            {item.resolution === 'corrected'
              ? 'Ver rectificación'
              : 'Ver reconocimiento'}
          </a>
        )}
      </p>
    </li>
  )
}
