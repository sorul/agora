import { useState } from 'react'
import { sourceReference } from '../api/format.ts'
import type { Citation } from '../api/types.ts'
import { type PassageState, citationAnchor } from '../debate/views.ts'

interface CitationListProps {
  citations: Citation[]
  // Markers inferred from the content, by position, for citations stored
  // without one (historical rows); `null` when unknown.
  markers?: (string | null)[]
  // Prefix of the item ids (the intervention's anchor), so the `[Fn]`
  // references of the text link to their citation.
  anchorScope?: string
  passages: Record<string, PassageState>
  onRequestPassage: (citation: Citation) => void
}

function Passage({ state }: { state: PassageState | undefined }) {
  if (state === undefined || state.status === 'loading') {
    return <p className="hint">Cargando fragmento…</p>
  }
  if (state.status === 'missing') {
    return (
      <p className="field-error">
        El fragmento ya no está disponible en el índice.
      </p>
    )
  }
  if (state.status === 'failed') {
    return <p className="field-error">{state.message}</p>
  }
  const { chunk } = state
  return (
    <>
      <blockquote className="passage-text">{chunk.text}</blockquote>
      <p className="meta">
        {`Documento local: ${sourceReference(chunk.filename, chunk.page, chunk.section)}`}
      </p>
    </>
  )
}

function CitationItem({
  citation,
  marker,
  anchorScope,
  passage,
  onRequestPassage,
}: {
  citation: Citation
  marker: string | null
  anchorScope: string | undefined
  passage: PassageState | undefined
  onRequestPassage: (citation: Citation) => void
}) {
  const [open, setOpen] = useState(false)
  const passageId = `passage-${citation.chunk_id}`

  const toggle = () => {
    if (!open && (passage === undefined || passage.status === 'failed')) {
      onRequestPassage(citation)
    }
    setOpen(!open)
  }

  return (
    <li
      id={
        marker !== null && anchorScope !== undefined
          ? citationAnchor(anchorScope, marker)
          : undefined
      }
    >
      {marker !== null && (
        <span
          className="citation-marker"
          title={
            citation.marker
              ? undefined
              : 'Marcador deducido del orden de aparición en el texto'
          }
        >{`[${marker}]`}</span>
      )}{' '}
      <span className="source">
        {sourceReference(citation.filename, citation.page, citation.section)}
      </span>
      <q className="excerpt">{citation.excerpt}</q>
      <button
        type="button"
        className="link"
        aria-expanded={open}
        aria-controls={passageId}
        onClick={toggle}
      >
        {open ? 'Ocultar fragmento' : 'Ver fragmento'}
      </button>
      {open && (
        <div id={passageId} className="passage">
          <Passage state={passage} />
        </div>
      )}
    </li>
  )
}

export function CitationList({
  citations,
  markers = [],
  anchorScope,
  passages,
  onRequestPassage,
}: CitationListProps) {
  return (
    <div className="citations">
      <p className="citations-title">Fuentes citadas</p>
      <ol aria-label="Fuentes citadas">
        {citations.map((citation, index) => (
          <CitationItem
            key={citation.chunk_id}
            citation={citation}
            marker={citation.marker ?? markers[index] ?? null}
            anchorScope={anchorScope}
            passage={passages[citation.chunk_id]}
            onRequestPassage={onRequestPassage}
          />
        ))}
      </ol>
    </div>
  )
}
