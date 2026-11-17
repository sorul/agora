import type { ReactNode } from 'react'
import type {
  Citation,
  EvidenceStatus,
  GroundingMode,
  InterventionKind,
} from '../api/types.ts'
import { EVIDENCE_STATUS_LABELS, KIND_LABELS } from '../debate/labels.ts'
import type { PassageState } from '../debate/views.ts'
import { CitationList } from './CitationList.tsx'

interface InterventionCardProps {
  acronym: string
  displayName: string
  partyName: string
  roundNumber: number
  kind: InterventionKind
  content: string
  mentions: string[]
  streaming?: boolean
  truncated?: boolean
  mode?: GroundingMode
  evidenceStatus?: EvidenceStatus | null
  citations?: Citation[]
  invalidMarkers?: string[]
  passages?: Record<string, PassageState>
  onRequestPassage?: (citation: Citation) => void
}

const UNVERIFIED = /(\[sin verificar\])/i

// Wraps every `[sin verificar]` marker so unsupported claims stand out.
function highlightUnverified(content: string): ReactNode[] {
  return content
    .split(UNVERIFIED)
    .map((part, index) =>
      index % 2 === 1 ? (
        <mark key={index} className="unverified">
          {part}
        </mark>
      ) : (
        part
      ),
    )
}

export function InterventionCard({
  acronym,
  displayName,
  partyName,
  roundNumber,
  kind,
  content,
  mentions,
  streaming = false,
  truncated = false,
  mode = 'simulation',
  evidenceStatus = null,
  citations = [],
  invalidMarkers = [],
  passages = {},
  onRequestPassage = () => {},
}: InterventionCardProps) {
  return (
    <article className="intervention" aria-busy={streaming}>
      <header>
        <span className="badge">{acronym}</span>
        <strong>{displayName}</strong>
        {partyName && <span className="party-name">{partyName}</span>}
        <span className="meta">{`Ronda ${roundNumber} · ${KIND_LABELS[kind]}`}</span>
        {mode === 'simulation' && (
          <span className="simulated">Declaración simulada</span>
        )}
        {mode === 'documentary' && evidenceStatus !== null && (
          <span className={`evidence evidence-${evidenceStatus}`}>
            {EVIDENCE_STATUS_LABELS[evidenceStatus]}
          </span>
        )}
      </header>
      <p className="content">{highlightUnverified(content)}</p>
      {citations.length > 0 && (
        <CitationList
          citations={citations}
          passages={passages}
          onRequestPassage={onRequestPassage}
        />
      )}
      {invalidMarkers.length > 0 && (
        <p className="invalid-markers">
          {`Referencias no válidas descartadas: ${invalidMarkers.join(', ')}`}
        </p>
      )}
      <footer>
        {mentions.length > 0 && (
          <span className="mentions">{`Se dirige a: ${mentions.join(', ')}`}</span>
        )}
        {streaming && <span className="streaming">Hablando…</span>}
        {truncated && (
          <span className="truncated">
            Intervención recortada al límite de palabras
          </span>
        )}
      </footer>
    </article>
  )
}
