// Maps reducer state to what the intervention list renders.

import type {
  ChunkOut,
  Citation,
  EvidenceStatus,
  GroundingMode,
  InterventionKind,
  Party,
} from '../api/types.ts'
import type { DebateState } from './debateReducer.ts'

export interface InterventionView {
  id: string
  acronym: string
  displayName: string
  partyName: string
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
  const stored = state.interventions.map<InterventionView>((i) => {
    const party = byId.get(i.speaker_id)
    return {
      id: i.id,
      acronym: party?.acronym ?? i.speaker_id,
      displayName: party?.spokesperson.display_name ?? i.speaker_id,
      partyName: party?.name ?? '',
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
    }
  })
  const live = Object.values(state.live)
    .sort((a, b) => a.sequence - b.sequence)
    .map<InterventionView>((l) => ({
      id: l.intervention_id,
      acronym: l.acronym,
      displayName: l.display_name,
      partyName: byId.get(l.party_id)?.name ?? '',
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
    }))
  return [...stored, ...live]
}
