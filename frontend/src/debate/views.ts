// Maps reducer state to what the intervention list renders.

import type {
  ChunkOut,
  Citation,
  ClaimKind,
  EvidenceRelation,
  EvidenceStatus,
  GroundingMode,
  InterventionKind,
  Party,
  RoundVerificationStatus,
  Uncertainty,
  VerificationAttempt,
  VerificationStatus,
} from '../api/types.ts'
import { NEUTRAL_PARTY_COLOR } from '../ui/partyColor.ts'
import { type MentionTarget, mentionTargets } from '../ui/richText.ts'
import type { DebateState } from './debateReducer.ts'

export interface InterventionView {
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
  mode: GroundingMode
  // Known once completed; live text has none yet.
  evidenceStatus: EvidenceStatus | null
  citations: Citation[]
  invalidMarkers: string[]
  // Participants by `@HANDLE`, shared by every view of the debate.
  mentionTargets: Map<string, MentionTarget>
}

// A cited passage fetched on demand, keyed by `chunk_id`.
export type PassageState =
  | { status: 'loading' }
  | { status: 'loaded'; chunk: ChunkOut }
  | { status: 'missing' }
  | { status: 'failed'; message: string }

export function interventionViews(state: DebateState): InterventionView[] {
  const byId = new Map<string, Party>(state.participants.map((p) => [p.id, p]))
  const mode = state.debate?.config.grounding_mode ?? 'simulation'
  const targets = mentionTargets(state.participants)
  const stored = state.interventions.map<InterventionView>((i) => {
    const party = byId.get(i.speaker_id)
    return {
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
      mode,
      evidenceStatus: i.evidence_status ?? null,
      citations: i.citations ?? [],
      invalidMarkers: i.invalid_citation_markers ?? [],
      mentionTargets: targets,
    }
  })
  const live = Object.values(state.live)
    .sort((a, b) => a.sequence - b.sequence)
    .map<InterventionView>((l) => ({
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
      mode,
      evidenceStatus: null,
      citations: [],
      invalidMarkers: [],
      mentionTargets: targets,
    }))
  return [...stored, ...live]
}

// DOM id of an intervention card, so findings can link to it.
export function interventionAnchor(interventionId: string): string {
  return `intervention-${interventionId}`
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
}

export interface RoundVerificationView {
  roundNumber: number
  status: RoundVerificationStatus
  error: string | null
  mode: GroundingMode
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
  const mode = state.debate?.config.grounding_mode ?? 'simulation'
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
    mode,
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
      })),
    })),
  }))
}

function sameText(a: string, b: string): boolean {
  const normalize = (value: string) =>
    value.trim().replace(/\s+/g, ' ').replace(/\.+$/, '').toLowerCase()
  return normalize(a) === normalize(b)
}
