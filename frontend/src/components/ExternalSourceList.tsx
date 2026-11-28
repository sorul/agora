import type { ExternalSourceOut, Party } from '../api/types.ts'
import { ExternalSourceSummary } from './ExternalCitationList.tsx'

// Outcome of the last promotion attempt of one source.
export type PromotionNote =
  | { kind: 'promoted' }
  | { kind: 'already'; message: string }

interface ExternalSourceListProps {
  sources: ExternalSourceOut[]
  // The debate's parties, in debate order: one group each.
  participants: Party[]
  notes: Record<string, PromotionNote>
  // Disables every action while a promotion runs.
  busy: boolean
  onPromote: (source: ExternalSourceOut) => void
}

const FACT_CHECKER = 'fact_checker'

interface SourceGroup {
  key: string
  title: string
  color: string | null
  sources: ExternalSourceOut[]
}

// One group per party whose searches returned sources (debate order),
// then the independent fact-checker, then sources with no search record.
// A source found by several agents is listed under each of them.
function groupSources(
  sources: ExternalSourceOut[],
  participants: Party[],
): SourceGroup[] {
  const by = (agent: string) =>
    sources.filter((s) => (s.retrieved_by ?? []).includes(agent))
  const groups: SourceGroup[] = participants.map((party) => ({
    key: party.id,
    title: party.name,
    color: party.color,
    sources: by(party.id),
  }))
  groups.push({
    key: FACT_CHECKER,
    title: 'Verificador independiente',
    color: null,
    sources: by(FACT_CHECKER),
  })
  const known = new Set([FACT_CHECKER, ...participants.map((p) => p.id)])
  groups.push({
    key: 'unattributed',
    title: 'Sin atribuir',
    color: null,
    sources: sources.filter(
      (s) => !(s.retrieved_by ?? []).some((agent) => known.has(agent)),
    ),
  })
  return groups.filter((group) => group.sources.length > 0)
}

// The debate's stored web sources, folded by default and grouped by who
// searched for them. None is ever added to the local corpus without the
// explicit «Añadir al corpus local» action.
export function ExternalSourceList({
  sources,
  participants,
  notes,
  busy,
  onPromote,
}: ExternalSourceListProps) {
  return (
    <details className="external-sources">
      <summary>{`Fuentes externas del debate (${sources.length})`}</summary>
      <p className="hint">
        Se guardan aparte de tus documentos locales y nunca se añaden al
        corpus sin tu confirmación. Cada fuente aparece bajo quien la buscó.
      </p>
      {groupSources(sources, participants).map((group) => (
        <section
          key={group.key}
          className="external-source-group"
          aria-label={group.title}
          style={
            group.color === null
              ? undefined
              : { borderLeftColor: group.color }
          }
        >
          <h4>{`${group.title} (${group.sources.length})`}</h4>
          <ul>
            {group.sources.map((source) => {
              const note = notes[source.source_id]
              const cited = (source.cited_by ?? []).includes(group.key)
              return (
                <li
                  key={source.source_id}
                  aria-label={source.title || source.url}
                >
                  <ExternalSourceSummary
                    url={source.url}
                    title={source.title}
                    publisher={source.publisher}
                    publishedDate={source.published_date}
                    retrievedAt={source.retrieved_at}
                    sourceKind={source.source_kind}
                  />
                  {cited && (
                    <span className="origin">Citada en sus intervenciones</span>
                  )}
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
      ))}
    </details>
  )
}
