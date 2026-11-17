// Maps reducer state to what the intervention list renders.

import type { InterventionKind, Party } from '../api/types.ts'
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
}

export function interventionViews(state: DebateState): InterventionView[] {
  const byId = new Map<string, Party>(state.participants.map((p) => [p.id, p]))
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
    }))
  return [...stored, ...live]
}
