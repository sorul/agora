import { formatDateTime } from '../api/format.ts'
import type { ExternalCitation } from '../api/types.ts'
import { externalDateText, sourceKindLabel } from '../debate/labels.ts'
import { externalCitationAnchor } from '../debate/views.ts'

interface ExternalSourceSummaryProps {
  url: string
  title: string | null
  publisher: string
  publishedDate: string | null
  retrievedAt: string
  sourceKind: string
}

// Title link (opened apart, never followed for ranking), publisher,
// dates and kind of an external web source. Shared by the citations of
// an intervention, the verification evidence and the debate's list.
export function ExternalSourceSummary({
  url,
  title,
  publisher,
  publishedDate,
  retrievedAt,
  sourceKind,
}: ExternalSourceSummaryProps) {
  return (
    <>
      <a
        className="source external-link"
        href={url}
        target="_blank"
        rel="noopener noreferrer nofollow"
      >
        {title || url}
      </a>
      <span className="meta external-meta">
        {[
          publisher,
          sourceKindLabel(sourceKind),
          externalDateText(publishedDate),
          `Consultado el ${formatDateTime(retrievedAt)}`,
        ].join(' · ')}
      </span>
    </>
  )
}

interface ExternalCitationListProps {
  citations: ExternalCitation[]
  // Prefix of the item ids (the intervention's anchor).
  anchorScope: string
}

export function ExternalCitationList({
  citations,
  anchorScope,
}: ExternalCitationListProps) {
  const title = 'Fuentes externas (búsqueda web)'
  return (
    <section className="citations external-citations" aria-label={title}>
      <p className="citations-title">{title}</p>
      <p className="hint">
        Resultados de búsqueda en internet: no son documentos locales ni
        prueba suficiente por sí solos.
      </p>
      <ol>
        {citations.map((c) => (
          <li
            key={`${c.marker}:${c.source_id}`}
            id={externalCitationAnchor(anchorScope, c.marker)}
          >
            <span className="external-marker">{`[${c.marker}]`}</span>{' '}
            <ExternalSourceSummary
              url={c.url}
              title={c.title}
              publisher={c.publisher}
              publishedDate={c.published_date}
              retrievedAt={c.retrieved_at}
              sourceKind={c.source_kind}
            />
            <q className="excerpt">{c.excerpt}</q>
          </li>
        ))}
      </ol>
    </section>
  )
}
