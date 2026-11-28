import type { ReactNode } from 'react'
import type {
  Citation,
  EvidenceStatus,
  ExternalCitation,
  InterventionKind,
} from '../api/types.ts'
import { sourceReference } from '../api/format.ts'
import {
  CITATION_VALIDATION_TITLE,
  CORRECTION_LABELS,
  EPISTEMIC_BADGES,
  EVIDENCE_STATUS_LABELS,
  KIND_LABELS,
  MARKER_LABELS,
  sourceKindLabel,
} from '../debate/labels.ts'
import {
  type AnswerRefView,
  type ChallengeChipView,
  type CorrectionView,
  type FlagView,
  type PassageState,
  citationAnchor,
  externalCitationAnchor,
  findingAnchor,
  interventionAnchor,
} from '../debate/views.ts'
import { partyColorVars } from '../ui/partyColor.ts'
import {
  type MentionTarget,
  inferCitationMarkers,
  tokenizeContent,
} from '../ui/richText.ts'
import { CitationList } from './CitationList.tsx'
import { ExternalCitationList } from './ExternalCitationList.tsx'
import { PartyBadge } from './PartyBadge.tsx'

interface InterventionCardProps {
  // DOM id, so fact-check findings can link to the card.
  anchorId?: string
  acronym: string
  partyName: string
  color: string
  // Shown, muted, only when it differs from the party name (historical
  // debates with fictional spokespeople).
  spokespersonName?: string | null
  roundNumber: number
  kind: InterventionKind
  content: string
  mentions: string[]
  streaming?: boolean
  truncated?: boolean
  evidenceStatus?: EvidenceStatus | null
  citations?: Citation[]
  // Web search debates: external sources cited with `[Wn]`, listed apart
  // from the local `citations`.
  externalCitations?: ExternalCitation[]
  invalidMarkers?: string[]
  passages?: Record<string, PassageState>
  onRequestPassage?: (citation: Citation) => void
  // Debate participants by handle; other `@HANDLE`s stay plain text.
  mentionTargets?: Map<string, MentionTarget>
  // Claim id by finding reference, to link resolution markers.
  findingRefs?: Map<string, string>
  // Natural-language corrections; the content is never altered.
  corrections?: CorrectionView[]
  // Direct challenges the turn raised (target party + kind).
  challenges?: ChallengeChipView[]
  // Parties whose challenges the turn answered.
  answers?: AnswerRefView[]
  // Repetition badges; the content is never altered.
  flags?: FlagView[]
  // Live turns: the hybrid coordinator's note, shown muted.
  selectionNote?: string | null
}

const NO_TARGETS = new Map<string, MentionTarget>()
const NO_REFS = new Map<string, string>()
const NO_CORRECTIONS: CorrectionView[] = []
const NO_CHALLENGES: ChallengeChipView[] = []
const NO_ANSWERS: AnswerRefView[] = []
const NO_FLAGS: FlagView[] = []
const NO_EXTERNAL: ExternalCitation[] = []
const NO_SCOPE = 'intervention'

// A resolvable evidence marker: where it links and what it says.
interface EvidenceRef {
  anchor: string
  title: string
  label: string
}

// Evidence markers by `F<n>` / `W<n>`: the local citations (by their
// stored or inferred marker) and the external sources of the turn.
function evidenceRefs(
  scope: string,
  content: string,
  citations: Citation[],
  external: ExternalCitation[],
  invalid: string[],
): Map<string, EvidenceRef> {
  const refs = new Map<string, EvidenceRef>()
  const inferred = inferCitationMarkers(content, citations.length, invalid)
  citations.forEach((c, index) => {
    const marker = c.marker ?? inferred[index]
    if (marker === null || refs.has(marker)) {
      return
    }
    const where = sourceReference(c.filename, c.page, c.section)
    refs.set(marker, {
      anchor: citationAnchor(scope, marker),
      title: `${where} — «${c.excerpt}»`,
      label: `Fuente ${marker}: ${where}`,
    })
  })
  for (const c of external) {
    const name = c.title || c.url
    refs.set(c.marker, {
      anchor: externalCitationAnchor(scope, c.marker),
      title: `${name} — ${c.publisher} · ${sourceKindLabel(c.source_kind)}`,
      label: `Fuente externa ${c.marker}: ${name} (${c.publisher})`,
    })
  }
  return refs
}

// Mentions keep their `@HANDLE` text. `[hipotético]` / `[sin verificar]`
// become discreet badges with a tooltip. Resolution markers become chips;
// the raw marker stays in `title`. Bare finding refs become the
// finding's label (a link when it is known). `[Fn]` / `[Wn]` markers
// become small superscript links to the cited passage or external
// source; one the turn did not cite stays as plain text (never dropped).
function renderContent(
  content: string,
  targets: Map<string, MentionTarget>,
  refs: Map<string, string>,
  evidence: Map<string, EvidenceRef>,
): ReactNode[] {
  return tokenizeContent(content, targets).map((token, index) => {
    switch (token.kind) {
      case 'text':
        return token.text
      case 'unverified':
      case 'hypothetical': {
        const badge = EPISTEMIC_BADGES[token.kind]
        return (
          <mark
            key={index}
            className={`${token.kind} epistemic-badge`}
            title={badge.title}
          >
            {badge.label}
          </mark>
        )
      }
      case 'resolution': {
        const label = `${MARKER_LABELS[token.resolution]} ${token.ref}`
        const claimId = refs.get(token.ref)
        const className = `resolution-marker resolution-marker-${token.resolution}`
        return claimId === undefined ? (
          <span key={index} className={className} title={token.text}>
            {label}
          </span>
        ) : (
          <a
            key={index}
            className={className}
            title={token.text}
            href={`#${findingAnchor(claimId)}`}
          >
            {label}
          </a>
        )
      }
      case 'findingRef': {
        // Same label as the finding in the verification panel.
        const claimId = refs.get(token.ref)
        return claimId === undefined ? (
          <span key={index} className="finding-ref">
            {token.ref}
          </span>
        ) : (
          <a
            key={index}
            className="finding-ref"
            href={`#${findingAnchor(claimId)}`}
          >
            {token.ref}
          </a>
        )
      }
      case 'evidenceRefs':
        return (
          <span key={index} className="evidence-refs">
            {token.markers.map((marker, position) => {
              const ref = evidence.get(marker)
              return ref === undefined ? (
                <span key={position} className="evidence-ref-unknown">
                  {`[${marker}]`}
                </span>
              ) : (
                <sup key={position} className="evidence-ref">
                  <a href={`#${ref.anchor}`} title={ref.title} aria-label={ref.label}>
                    {marker}
                  </a>
                </sup>
              )
            })}
          </span>
        )
      case 'mention':
        return (
          <abbr
            key={index}
            className="mention"
            title={token.target.name}
            style={partyColorVars(token.target.color)}
          >
            {token.text}
          </abbr>
        )
    }
  })
}

export function InterventionCard({
  anchorId,
  acronym,
  partyName,
  color,
  spokespersonName = null,
  roundNumber,
  kind,
  content,
  mentions,
  streaming = false,
  truncated = false,
  evidenceStatus = null,
  citations = [],
  externalCitations = NO_EXTERNAL,
  invalidMarkers = [],
  passages = {},
  onRequestPassage = () => {},
  mentionTargets = NO_TARGETS,
  findingRefs = NO_REFS,
  corrections = NO_CORRECTIONS,
  challenges = NO_CHALLENGES,
  answers = NO_ANSWERS,
  flags = NO_FLAGS,
  selectionNote = null,
}: InterventionCardProps) {
  const scope = anchorId ?? NO_SCOPE
  const evidence = evidenceRefs(
    scope,
    content,
    citations,
    externalCitations,
    invalidMarkers,
  )
  return (
    <article
      id={anchorId}
      className="intervention"
      aria-busy={streaming}
      style={partyColorVars(color)}
    >
      <header>
        <h3 className="party-title">{partyName}</h3>
        <PartyBadge
          name={partyName}
          acronym={acronym}
          color={color}
          show="handle"
        />
        {spokespersonName && spokespersonName !== partyName && (
          <span className="spokesperson">{spokespersonName}</span>
        )}
        <span className="meta">{`Ronda ${roundNumber} · ${KIND_LABELS[kind]}`}</span>
        {evidenceStatus !== null && (
          // Citation validation, not the independent fact-check.
          <span className={`evidence evidence-${evidenceStatus}`}>
            <span className="evidence-kind">{`${CITATION_VALIDATION_TITLE}: `}</span>
            {EVIDENCE_STATUS_LABELS[evidenceStatus]}
          </span>
        )}
        {flags.map((f) => (
          <span key={f.key} className="repetition-flag" title={f.title}>
            {f.label}
          </span>
        ))}
      </header>
      {answers.length > 0 && (
        <p className="answers-ref">
          {'Responde a '}
          {answers.map((a, index) => (
            <span key={a.party.acronym}>
              {index > 0 && ', '}
              <a
                href={`#${interventionAnchor(a.sourceInterventionId)}`}
                style={partyColorVars(a.party.color)}
                title={a.party.name}
              >
                {`@${a.party.acronym}`}
              </a>
            </span>
          ))}
        </p>
      )}
      <p className="content">{renderContent(content, mentionTargets, findingRefs, evidence)}</p>
      {corrections.length > 0 && (
        <ul className="corrections" aria-label="Rectificaciones">
          {corrections.map((c) => (
            <li key={c.claimId}>
              <a
                className={`resolution-marker resolution-marker-${c.kind}`}
                href={`#${findingAnchor(c.claimId)}`}
              >
                {`${CORRECTION_LABELS[c.kind]} ${c.ref}`}
              </a>
            </li>
          ))}
        </ul>
      )}
      {challenges.length > 0 && (
        <ul className="challenge-chips" aria-label="Interpelaciones">
          {challenges.map((c) => (
            <li
              key={c.id}
              className={`challenge-chip challenge-${c.kind}`}
              title={c.pending ? 'Pendiente de respuesta' : undefined}
            >
              <span className="challenge-kind">{c.label}</span>
              <PartyBadge
                name={c.target.name}
                acronym={c.target.acronym}
                color={c.target.color}
                show="handle"
              />
            </li>
          ))}
        </ul>
      )}
      {citations.length > 0 && (
        <CitationList
          citations={citations}
          markers={inferCitationMarkers(content, citations.length, invalidMarkers)}
          anchorScope={scope}
          passages={passages}
          onRequestPassage={onRequestPassage}
        />
      )}
      {externalCitations.length > 0 && (
        <ExternalCitationList
          citations={externalCitations}
          anchorScope={scope}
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
        {selectionNote && (
          <span className="selection-note" title="Nota del coordinador">
            {selectionNote}
          </span>
        )}
        {truncated && (
          <span className="truncated">
            Intervención recortada al límite de palabras
          </span>
        )}
      </footer>
    </article>
  )
}
