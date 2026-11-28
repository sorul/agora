// Maps reducer state to what the intervention list renders.

import type {
  Challenge,
  ChallengeKind,
  ChunkOut,
  Citation,
  ExternalCitation,
  ClaimKind,
  ClaimResolution,
  EvidenceRelation,
  EvidenceStatus,
  FindingFlag,
  Intervention,
  InterventionKind,
  ModeratorMessageKind,
  Party,
  RepetitionFlag,
  RoundVerificationStatus,
  Uncertainty,
  VerificationAttempt,
  VerificationStatus,
} from '../api/types.ts'
import { MODERATOR_SPEAKER_ID } from '../api/types.ts'
import { NEUTRAL_PARTY_COLOR } from '../ui/partyColor.ts'
import {
  type MentionTarget,
  markerRefs,
  mentionTargets,
} from '../ui/richText.ts'
import type { DebateState } from './debateReducer.ts'
import { CHALLENGE_KIND_LABELS, REPETITION_LABELS } from './labels.ts'
import {
  type QuestionStatusView,
  questionFor,
  questionStatusView,
} from './questions.ts'

export interface InterventionView {
  role: 'party'
  id: string
  acronym: string
  partyName: string
  color: string
  // Equals the party name for real parties; the card hides it then.
  spokespersonName: string
  roundNumber: number
  kind: InterventionKind
  content: string
  // Acronyms of the parties addressed with `@ACRONYM`.
  mentions: string[]
  streaming: boolean
  truncated: boolean
  // Known once completed; live text has none yet.
  evidenceStatus: EvidenceStatus | null
  citations: Citation[]
  // Web search debates: cited external sources, apart from `citations`.
  externalCitations: ExternalCitation[]
  invalidMarkers: string[]
  // Participants by `@HANDLE`, shared by every view of the debate.
  mentionTargets: Map<string, MentionTarget>
  // Claim id by finding reference (`V-…`), to link resolution markers.
  findingRefs: Map<string, string>
  // Natural-language corrections, minus those still shown as a marker in
  // historical content.
  corrections: CorrectionView[]
  // Direct challenges this turn raised, oldest first.
  challenges: ChallengeChipView[]
  // Parties whose challenges this turn answered (once per party).
  answers: AnswerRefView[]
  // Repetition badges (diagnostic; the content is never altered).
  flags: FlagView[]
  // Live turns only: the hybrid coordinator's note for the moderator.
  selectionNote: string | null
}

export interface ChallengeChipView {
  id: number
  kind: ChallengeKind
  label: string
  target: PartyView
  pending: boolean
}

export interface AnswerRefView {
  party: PartyView
  // The challenging turn, to link to it.
  sourceInterventionId: string
}

export interface FlagView {
  key: string
  label: string
  // Spanish explanation shown as a tooltip.
  title: string
}

export interface CorrectionView {
  claimId: string
  ref: string
  kind: 'corrected' | 'acknowledged'
}

export interface ModeratorMessageView {
  role: 'moderator'
  id: string
  roundNumber: number
  content: string
  messageKind: ModeratorMessageKind
  // `null` when addressed to every party.
  recipient: PartyView | null
  // Party intervention the message is about.
  refersTo: string | null
  // Outcome of a message addressed to one party; `null` otherwise.
  question: QuestionStatusView | null
}

export interface TopicChangeView {
  role: 'topic'
  id: string
  roundNumber: number
  topic: string
}

// One transcript entry, in order.
export type TranscriptView =
  | InterventionView
  | ModeratorMessageView
  | TopicChangeView

export function isModeratorRow(intervention: Intervention): boolean {
  return (
    intervention.speaker_id === MODERATOR_SPEAKER_ID ||
    intervention.kind === 'moderator' ||
    intervention.kind === 'topic_change'
  )
}

// A cited passage fetched on demand, keyed by `chunk_id`.
export type PassageState =
  | { status: 'loading' }
  | { status: 'loaded'; chunk: ChunkOut }
  | { status: 'missing' }
  | { status: 'failed'; message: string }

export function interventionViews(state: DebateState): TranscriptView[] {
  const byId = new Map<string, Party>(state.participants.map((p) => [p.id, p]))
  const targets = mentionTargets(state.participants)
  const refs = findingRefs(state)
  const stored = state.interventions.map<TranscriptView>((i) => {
    if (i.kind === 'topic_change') {
      return {
        role: 'topic',
        id: i.id,
        roundNumber: i.round_number,
        topic: i.content,
      }
    }
    if (isModeratorRow(i)) {
      const addressed = i.addressed_to[0]
      const recipient = addressed === undefined ? undefined : byId.get(addressed)
      return {
        role: 'moderator',
        id: i.id,
        roundNumber: i.round_number,
        content: i.content,
        messageKind: i.message_kind ?? 'question',
        recipient:
          addressed === undefined
            ? null
            : {
                name: recipient?.name ?? addressed,
                acronym: recipient?.acronym ?? addressed,
                color: recipient?.color ?? NEUTRAL_PARTY_COLOR,
              },
        refersTo: i.refers_to_intervention_id ?? null,
        question: questionView(state, i.id),
      }
    }
    const party = byId.get(i.speaker_id)
    const shown = markerRefs(i.content)
    return {
      role: 'party',
      id: i.id,
      acronym: party?.acronym ?? i.speaker_id,
      partyName: party?.name ?? i.speaker_id,
      color: party?.color ?? NEUTRAL_PARTY_COLOR,
      spokespersonName: party?.spokesperson.display_name ?? i.speaker_id,
      roundNumber: i.round_number,
      kind: i.kind,
      content: i.content,
      mentions: i.addressed_to.map((id) => byId.get(id)?.acronym ?? id),
      streaming: false,
      truncated: i.truncated,
      evidenceStatus: i.evidence_status ?? null,
      citations: i.citations ?? [],
      externalCitations: i.external_citations ?? [],
      invalidMarkers: i.invalid_citation_markers ?? [],
      mentionTargets: targets,
      findingRefs: refs,
      corrections: (i.corrections ?? [])
        .filter((c) => !shown.has(`V-${c.ref.slice(2).toLowerCase()}`))
        .map((c) => ({ claimId: c.claim_id, ref: c.ref, kind: c.kind })),
      challenges: state.challenges
        .filter((c) => c.source_intervention_id === i.id)
        .map((c) => ({
          id: c.id,
          kind: c.kind,
          label: CHALLENGE_KIND_LABELS[c.kind] ?? c.kind,
          target: partyView(byId, c.target_agent_id),
          pending: c.status === 'pending',
        })),
      answers: answerRefs(state.challenges, i.id, byId),
      flags: (i.repetition_flags ?? []).map((f, index) => ({
        key: `${f.id ?? 'n'}-${index}`,
        label: REPETITION_LABELS[f.kind] ?? 'Repetición',
        title: flagTitle(f, byId),
      })),
      selectionNote: null,
    }
  })
  const live = Object.values(state.live)
    .sort((a, b) => a.sequence - b.sequence)
    .map<InterventionView>((l) => ({
      role: 'party',
      id: l.intervention_id,
      acronym: l.acronym,
      partyName: byId.get(l.party_id)?.name ?? l.display_name,
      color: byId.get(l.party_id)?.color ?? NEUTRAL_PARTY_COLOR,
      spokespersonName: l.display_name,
      roundNumber: l.round_number,
      kind: l.kind,
      content: l.text,
      mentions: [],
      streaming: true,
      truncated: false,
      evidenceStatus: null,
      citations: [],
      externalCitations: [],
      invalidMarkers: [],
      mentionTargets: targets,
      findingRefs: refs,
      corrections: [],
      challenges: [],
      answers: [],
      flags: [],
      selectionNote: l.selection_note ?? null,
    }))
  return [...stored, ...live]
}

function partyView(byId: Map<string, Party>, partyId: string): PartyView {
  const party = byId.get(partyId)
  return {
    name: party?.name ?? partyId,
    acronym: party?.acronym ?? partyId,
    color: party?.color ?? NEUTRAL_PARTY_COLOR,
  }
}

function answerRefs(
  challenges: Challenge[],
  interventionId: string,
  byId: Map<string, Party>,
): AnswerRefView[] {
  const seen = new Set<string>()
  const refs: AnswerRefView[] = []
  for (const c of challenges) {
    if (
      c.status !== 'answered' ||
      c.resolved_by_intervention_id !== interventionId ||
      seen.has(c.source_agent_id)
    ) {
      continue
    }
    seen.add(c.source_agent_id)
    refs.push({
      party: partyView(byId, c.source_agent_id),
      sourceInterventionId: c.source_intervention_id,
    })
  }
  return refs
}

function score(value: number | null, digits: number): string | null {
  return value === null ? null : value.toFixed(digits).replace('.', ',')
}

// Spanish tooltip of a repetition flag, built from its structured fields.
export function flagTitle(
  flag: RepetitionFlag,
  byId: Map<string, Party>,
): string {
  const other =
    flag.counterpart_id === null
      ? 'otro partido'
      : `@${partyView(byId, flag.counterpart_id).acronym}`
  const scores = [
    score(flag.ngram_score, 2) === null
      ? null
      : `3-gramas ${score(flag.ngram_score, 2)}`,
    score(flag.embedding_score, 3) === null
      ? null
      : `similitud ${score(flag.embedding_score, 3)}`,
  ].filter((part) => part !== null)
  const base = {
    exact: 'Repite literalmente una intervención anterior del mismo partido.',
    near_duplicate:
      'Muy parecida a una intervención anterior del mismo partido.',
    circular_exchange: `Repite el mismo intercambio con ${other}.`,
    repeated_challenge: `Repite un reto que ${other} ya respondió.`,
  }[flag.kind] ?? 'Repetición detectada.'
  const parts = [base]
  if (scores.length > 0) parts.push(`(${scores.join(', ')})`)
  if (flag.after_topic_change) {
    parts.push('Retoma un argumento anterior al cambio de tema.')
  }
  return parts.join(' ')
}

export interface PendingReplyView {
  id: number
  kindLabel: string
  // The party that owes the reply.
  debtor: PartyView
  // The party that raised the challenge.
  creditor: PartyView
  roundNumber: number
  sourceInterventionId: string
}

// Pending challenges: who owes a reply to whom, oldest first.
export function pendingReplyViews(state: DebateState): PendingReplyView[] {
  const byId = new Map<string, Party>(state.participants.map((p) => [p.id, p]))
  return state.challenges
    .filter((c) => c.status === 'pending')
    .map((c) => ({
      id: c.id,
      kindLabel: CHALLENGE_KIND_LABELS[c.kind] ?? c.kind,
      debtor: partyView(byId, c.target_agent_id),
      creditor: partyView(byId, c.source_agent_id),
      roundNumber: c.round_number,
      sourceInterventionId: c.source_intervention_id,
    }))
}

// The party streaming right now, if any.
function questionView(
  state: DebateState,
  moderatorInterventionId: string,
): QuestionStatusView | null {
  const question = questionFor(state.directedQuestions, moderatorInterventionId)
  return question === null ? null : questionStatusView(question)
}

export function speakingParty(state: DebateState): PartyView | null {
  const [live] = Object.values(state.live).sort(
    (a, b) => a.sequence - b.sequence,
  )
  if (live === undefined) {
    return null
  }
  const party = state.participants.find((p) => p.id === live.party_id)
  return {
    name: party?.name ?? live.display_name,
    acronym: live.acronym,
    color: party?.color ?? NEUTRAL_PARTY_COLOR,
  }
}

function findingRefs(state: DebateState): Map<string, string> {
  const refs = new Map<string, string>()
  for (const v of state.verifications) {
    for (const f of v.findings) {
      // Same normalization as the marker tokens: `V-` + lowercase hex.
      if (f.ref !== undefined) {
        refs.set(`V-${f.ref.slice(2).toLowerCase()}`, f.claim_id)
      }
    }
  }
  return refs
}

// DOM id of an intervention card, so findings can link to it.
export function interventionAnchor(interventionId: string): string {
  return `intervention-${interventionId}`
}

// DOM id of an external citation of one intervention (`scope` is its
// anchor), so its `[Wn]` markers can link to it.
// DOM id of a local citation of an intervention, by its `F<n>` marker.
export function citationAnchor(scope: string, marker: string): string {
  return `${scope}-cite-${marker}`
}

export function externalCitationAnchor(scope: string, marker: string): string {
  return `${scope}-ext-${marker}`
}

// DOM id of a finding, so pending contradictions and markers link to it.
export function findingAnchor(claimId: string): string {
  return `finding-${claimId}`
}

export interface PartyView {
  name: string
  acronym: string
  color: string
}

export interface EvidenceView {
  marker: string
  chunkId: string
  filename: string
  party: PartyView | null
  relation: EvidenceRelation
  excerpt: string
  // Metadata snapshot at verification time; `null` when unknown.
  publicationDate: string | null
  documentVersion: string | null
}

// An external source a verdict relies on (web search debates).
export interface ExternalEvidenceView {
  marker: string
  sourceId: string
  url: string
  title: string | null
  publisher: string
  publishedDate: string | null
  retrievedAt: string
  sourceKind: string
  relation: EvidenceRelation
  excerpt: string
}

export interface FindingView {
  id: string
  interventionId: string
  // Responsible party: the claim's party, else the speaker.
  party: PartyView
  // Party whose position is described, for `party_position` claims.
  targetParty: PartyView | null
  kind: ClaimKind
  quote: string
  // Normalized claim, only when it differs from the quote.
  normalized: string | null
  status: VerificationStatus | null
  explanation: string | null
  uncertainty: Uncertainty | null
  fromCache: boolean
  evidence: EvidenceView[]
  // Web search debates: sources the fact-checker found on the web.
  externalEvidence: ExternalEvidenceView[]
  // `null` in payloads older than Phase 3.1.
  ref: string | null
  roundNumber: number
  // Only meaningful for contradicted claims.
  resolution: ClaimResolution
  resolvedBy: string | null
  flags: FindingFlag[]
}

export interface RoundVerificationView {
  roundNumber: number
  status: RoundVerificationStatus
  error: string | null
  // Current attempt; `null` for rounds verified before Phase 3.1.
  attempt: number | null
  // Oldest first.
  attempts: VerificationAttempt[]
  findings: FindingView[]
}

// Round whose failed verification waits for the moderator: the latest
// `failed` / `paused` one while the debate is `awaiting_verification`.
export function awaitingRound(state: DebateState): number | null {
  if (state.debate?.status !== 'awaiting_verification') {
    return null
  }
  const candidates = state.verifications.filter(
    (v) => v.status === 'failed' || v.status === 'paused',
  )
  return candidates.at(-1)?.round_number ?? null
}

export function verificationViews(
  state: DebateState,
): RoundVerificationView[] {
  const byId = new Map<string, Party>(state.participants.map((p) => [p.id, p]))
  const party = (id: string): PartyView => {
    const known = byId.get(id)
    return {
      name: known?.name ?? id,
      acronym: known?.acronym ?? id,
      color: known?.color ?? NEUTRAL_PARTY_COLOR,
    }
  }
  return state.verifications.map((v) => ({
    roundNumber: v.round_number,
    status: v.status,
    error: v.error,
    attempt: v.attempt ?? null,
    attempts: v.attempts ?? [],
    findings: v.findings.map((f) => ({
      id: f.claim_id,
      interventionId: f.intervention_id,
      party: party(f.party_id ?? f.speaker_id),
      targetParty: f.target_party_id === null ? null : party(f.target_party_id),
      kind: f.kind,
      quote: f.quote,
      normalized: sameText(f.text, f.quote) ? null : f.text,
      status: f.status,
      explanation: f.explanation,
      uncertainty: f.uncertainty,
      fromCache: f.from_cache,
      evidence: f.evidence.map((e) => ({
        marker: e.marker,
        chunkId: e.chunk_id,
        filename: e.filename,
        party: e.party_id === null ? null : party(e.party_id),
        relation: e.relation,
        excerpt: e.excerpt,
        publicationDate: e.publication_date ?? null,
        documentVersion: e.document_version ?? null,
      })),
      externalEvidence: (f.external_evidence ?? []).map((e) => ({
        marker: e.marker,
        sourceId: e.source_id,
        url: e.url,
        title: e.title,
        publisher: e.publisher,
        publishedDate: e.published_date,
        retrievedAt: e.retrieved_at,
        sourceKind: e.source_kind,
        relation: e.relation,
        excerpt: e.excerpt,
      })),
      ref: f.ref ?? null,
      roundNumber: f.round_number ?? v.round_number,
      resolution: f.resolution ?? 'open',
      resolvedBy: f.resolved_by_intervention_id ?? null,
      flags: f.flags ?? [],
    })),
  }))
}

export interface ContradictionView {
  claimId: string
  ref: string | null
  roundNumber: number
  party: PartyView
  quote: string
  resolution: ClaimResolution
  interventionId: string
  // Intervention that corrected or acknowledged it.
  resolvedBy: string | null
}

export interface ContradictionsView {
  // Contradicted and not corrected (open or acknowledged).
  pending: ContradictionView[]
  corrected: ContradictionView[]
}

// Derived, never stored: contradicted findings of rounds whose
// verification completed (skipped, failed or pending rounds have no
// verdicts to rely on). `insufficient_evidence` is never a contradiction.
export function contradictionViews(state: DebateState): ContradictionsView {
  const pending: ContradictionView[] = []
  const corrected: ContradictionView[] = []
  for (const round of verificationViews(state)) {
    if (round.status !== 'completed') continue
    for (const f of round.findings) {
      if (f.status !== 'contradicted') continue
      const item: ContradictionView = {
        claimId: f.id,
        ref: f.ref,
        roundNumber: f.roundNumber,
        party: f.party,
        quote: f.quote,
        resolution: f.resolution,
        interventionId: f.interventionId,
        resolvedBy: f.resolvedBy,
      }
      if (f.resolution === 'corrected') corrected.push(item)
      else pending.push(item)
    }
  }
  return { pending, corrected }
}

function sameText(a: string, b: string): boolean {
  const normalize = (value: string) =>
    value.trim().replace(/\s+/g, ' ').replace(/\.+$/, '').toLowerCase()
  return normalize(a) === normalize(b)
}
