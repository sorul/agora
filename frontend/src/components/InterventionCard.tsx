import type { InterventionKind } from '../api/types.ts'
import { KIND_LABELS } from '../debate/labels.ts'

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
}: InterventionCardProps) {
  return (
    <article className="intervention" aria-busy={streaming}>
      <header>
        <span className="badge">{acronym}</span>
        <strong>{displayName}</strong>
        {partyName && <span className="party-name">{partyName}</span>}
        <span className="meta">{`Ronda ${roundNumber} · ${KIND_LABELS[kind]}`}</span>
        <span className="simulated">Declaración simulada</span>
      </header>
      <p className="content">{content}</p>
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
