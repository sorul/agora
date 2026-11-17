import type { InterventionView } from '../debate/views.ts'
import { InterventionCard } from './InterventionCard.tsx'

interface InterventionListProps {
  items: InterventionView[]
}

export function InterventionList({ items }: InterventionListProps) {
  return (
    <section
      className="interventions"
      aria-label="Intervenciones"
      aria-live="polite"
    >
      {items.length === 0 ? (
        <p className="hint">Todavía no hay intervenciones.</p>
      ) : (
        items.map(({ id, ...item }) => <InterventionCard key={id} {...item} />)
      )}
    </section>
  )
}
