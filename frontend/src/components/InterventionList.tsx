import type { ReactNode } from 'react'
import type { Citation } from '../api/types.ts'
import {
  type PassageState,
  type RoundVerificationView,
  type TranscriptView,
  interventionAnchor,
} from '../debate/views.ts'
import { InterventionCard } from './InterventionCard.tsx'
import { ModeratorMessageCard, TopicDivider } from './ModeratorEntry.tsx'
import {
  RoundVerificationPanel,
  type VerificationDecisionControls,
} from './RoundVerificationPanel.tsx'

interface InterventionListProps {
  items: TranscriptView[]
  passages?: Record<string, PassageState>
  onRequestPassage?: (citation: Citation) => void
  // Shown after the interventions of their round.
  verifications?: RoundVerificationView[]
  // Moderator controls for the round awaiting a decision, if any.
  decision?: { roundNumber: number; controls: VerificationDecisionControls }
}

export function InterventionList({
  items,
  passages,
  onRequestPassage,
  verifications = [],
  decision,
}: InterventionListProps) {
  const byRound = new Map(verifications.map((v) => [v.roundNumber, v]))
  const rounds = [
    ...new Set([
      ...items.map((i) => i.roundNumber),
      ...verifications.map((v) => v.roundNumber),
    ]),
  ].sort((a, b) => a - b)
  const nodes: ReactNode[] = []
  for (const round of rounds) {
    for (const item of items.filter((i) => i.roundNumber === round)) {
      nodes.push(renderItem(item, passages, onRequestPassage))
    }
    const verification = byRound.get(round)
    if (verification !== undefined) {
      nodes.push(
        <RoundVerificationPanel
          key={`verification-${round}`}
          view={verification}
          decision={
            decision?.roundNumber === round ? decision.controls : undefined
          }
        />,
      )
    }
  }
  return (
    <section
      className="interventions"
      aria-label="Intervenciones"
      aria-live="polite"
    >
      {items.length === 0 && (
        <p className="hint">Todavía no hay intervenciones.</p>
      )}
      {nodes}
    </section>
  )
}

function renderItem(
  item: TranscriptView,
  passages: InterventionListProps['passages'],
  onRequestPassage: InterventionListProps['onRequestPassage'],
): ReactNode {
  if (item.role === 'topic') {
    return <TopicDivider key={item.id} topic={item.topic} />
  }
  if (item.role === 'moderator') {
    const { id, role: _role, ...message } = item
    return (
      <ModeratorMessageCard
        key={id}
        anchorId={interventionAnchor(id)}
        {...message}
      />
    )
  }
  const { id, role: _role, ...party } = item
  return (
    <InterventionCard
      key={id}
      anchorId={interventionAnchor(id)}
      {...party}
      passages={passages}
      onRequestPassage={onRequestPassage}
    />
  )
}
