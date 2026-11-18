// Maps reducer state to what the intervention list renders.

import type {
  ChunkOut,
  Citation,
  EvidenceStatus,
  GroundingMode,
  InterventionKind,
  Party,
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
