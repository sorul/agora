import { type PendingReplyView, interventionAnchor } from '../debate/views.ts'
import { PartyBadge } from './PartyBadge.tsx'

interface PendingRepliesProps {
  items: PendingReplyView[]
}

// Pending direct challenges: who owes a reply to whom. Compact, and
// hidden when nobody owes one.
export function PendingReplies({ items }: PendingRepliesProps) {
  if (items.length === 0) {
    return null
  }
  return (
    <section className="pending-replies" aria-label="Réplicas pendientes">
      <h3>Réplicas pendientes</h3>
      <ul>
        {items.map((item) => (
          <li key={item.id} className="pending-reply">
            <PartyBadge
              name={item.debtor.name}
              acronym={item.debtor.acronym}
              color={item.debtor.color}
              show="handle"
            />
            <span className="pending-reply-text">debe responder a</span>
            <PartyBadge
              name={item.creditor.name}
              acronym={item.creditor.acronym}
              color={item.creditor.color}
              show="handle"
            />
            <a
              className="meta"
              href={`#${interventionAnchor(item.sourceInterventionId)}`}
            >
              {`${item.kindLabel} · Ronda ${item.roundNumber}`}
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}
