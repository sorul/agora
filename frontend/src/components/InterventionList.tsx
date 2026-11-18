import type { Citation } from '../api/types.ts'
import type { InterventionView, PassageState } from '../debate/views.ts'
import { InterventionCard } from './InterventionCard.tsx'

interface InterventionListProps {
  items: InterventionView[]
  passages?: Record<string, PassageState>
  onRequestPassage?: (citation: Citation) => void
}

export function InterventionList({
  items,
  passages,
  onRequestPassage,
}: InterventionListProps) {
  return (
    <section
      className="interventions"
      aria-label="Intervenciones"
      aria-live="polite"
    >
      {items.length === 0 ? (
        <p className="hint">Todavía no hay intervenciones.</p>
      ) : (
        items.map(({ id, ...item }) => (
          <InterventionCard
            key={id}
            {...item}
            passages={passages}
            onRequestPassage={onRequestPassage}
          />
        ))
      )}
    </section>
  )
}
