import type { ExternalSourceOut } from '../api/types.ts'
import { ExternalSourceSummary } from './ExternalCitationList.tsx'

// Outcome of the last promotion attempt of one source.
export type PromotionNote =
  | { kind: 'promoted' }
  | { kind: 'already'; message: string }

interface ExternalSourceListProps {
  sources: ExternalSourceOut[]
  notes: Record<string, PromotionNote>
  // Disables every action while a promotion runs.
  busy: boolean
  onPromote: (source: ExternalSourceOut) => void
}

// The debate's stored web sources. None is ever added to the local
// corpus without the explicit «Añadir al corpus local» action.
export function ExternalSourceList({
  sources,
  notes,
  busy,
  onPromote,
}: ExternalSourceListProps) {
  return (
    <section
      className="external-sources"
      aria-label="Fuentes externas del debate"
    >
      <h3>Fuentes externas del debate</h3>
      <p className="hint">
        Se guardan aparte de tus documentos locales y nunca se añaden al
        corpus sin tu confirmación.
      </p>
      <ul>
        {sources.map((source) => {
          const note = notes[source.source_id]
          return (
            <li key={source.source_id} aria-label={source.title || source.url}>
              <ExternalSourceSummary
                url={source.url}
                title={source.title}
                publisher={source.publisher}
                publishedDate={source.published_date}
                retrievedAt={source.retrieved_at}
                sourceKind={source.source_kind}
              />
              {note?.kind === 'already' ? (
                <span className="meta" role="status">
                  {note.message}
                </span>
              ) : source.promoted || note?.kind === 'promoted' ? (
                <span className="origin" role="status">
                  Añadida al corpus local
                </span>
              ) : (
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={() => onPromote(source)}
                >
                  Añadir al corpus local
                </button>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}
