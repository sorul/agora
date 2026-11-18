import type { ModeratorMessageKind } from '../api/types.ts'
import { MESSAGE_KIND_LABELS } from '../debate/labels.ts'
import { type PartyView, interventionAnchor } from '../debate/views.ts'
import { NEUTRAL_PARTY_COLOR, partyColorVars } from '../ui/partyColor.ts'

interface ModeratorMessageCardProps {
  anchorId?: string
  roundNumber: number
  content: string
  messageKind: ModeratorMessageKind
  // `null` when addressed to every party.
  recipient: PartyView | null
  refersTo: string | null
}

// Neutral style, never a party color except on the recipient chip, which
// always carries the party name as text.
export function ModeratorMessageCard({
  anchorId,
  roundNumber,
  content,
  messageKind,
  recipient,
  refersTo,
}: ModeratorMessageCardProps) {
  return (
    <article id={anchorId} className="moderator-message">
      <header>
        <h3 className="moderator-title">Moderador</h3>
        <span className="message-kind">{MESSAGE_KIND_LABELS[messageKind]}</span>
        <span
          className="recipient-chip"
          style={partyColorVars(recipient?.color ?? NEUTRAL_PARTY_COLOR)}
          title={recipient === null ? undefined : `@${recipient.acronym}`}
        >
          {`→ ${recipient?.name ?? 'Todos'}`}
        </span>
        <span className="meta">{`Ronda ${roundNumber}`}</span>
      </header>
      <p className="content">{content}</p>
      {refersTo !== null && (
        <p className="meta">
          <a href={`#${interventionAnchor(refersTo)}`}>
            Sobre una intervención anterior
          </a>
        </p>
      )}
    </article>
  )
}

// A topic change set by the moderator, inline in the transcript.
export function TopicDivider({ topic }: { topic: string }) {
  return <p className="topic-divider">{`Nuevo tema: ${topic}`}</p>
}
