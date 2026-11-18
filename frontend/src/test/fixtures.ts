import type {
  Citation,
  DebateConfig,
  DebateDefaults,
  DebateDetail,
  DocumentOut,
  Intervention,
  Party,
} from '../api/types.ts'
import type {
  InterventionStartedPayload,
  ServerEvent,
  SnapshotEvent,
} from '../debate/protocol.ts'

export const DEBATE_ID = 'debate-1'

export const defaults: DebateConfig = {
  rounds: 3,
  max_interventions_per_round: 10,
  max_words_per_intervention: 300,
  max_cost_eur: '1',
  web_search_enabled: false,
  grounding_mode: 'simulation',
  memory_recent_interventions: 10,
}

export const debateDefaults: DebateDefaults = {
  ...defaults,
  grounding_modes: ['simulation', 'documentary'],
}

function party(
  id: string,
  acronym: string,
  name: string,
  spokesperson: string,
  color: string,
  isFictional = true,
) {
  return {
    id,
    name,
    acronym,
    color,
    description: isFictional ? `Descripción de ${name}` : '',
    is_fictional: isFictional,
    spokesperson: {
      id: isFictional ? `sp-${id}` : `portavoz-${id}`,
      display_name: spokesperson,
      communication_style: 'sereno',
      rhetorical_traits: [],
    },
  } satisfies Party
}

// Fictional parties of historical debates: personal spokesperson names.
export const parties: Party[] = [
  party('p-alfa', 'PAL', 'Partido Alfa', 'Ana Alfa', '#2F6FB0'),
  party('p-beta', 'PBE', 'Partido Beta', 'Bruno Beta', '#B3261E'),
  party('p-gamma', 'PGA', 'Partido Gamma', 'Gema Gamma', '#1E7A3C'),
]

function real(id: string, acronym: string, name: string, color: string) {
  return party(id, acronym, name, name, color, false)
}

// The real catalog as `GET /api/parties` lists it, in catalog order.
export const realParties: Party[] = [
  real('psoe', 'PSOE', 'PSOE', '#E30613'),
  real('pp', 'PP', 'PP', '#0056A6'),
  real('podemos', 'PODEMOS', 'Podemos', '#6E2C91'),
  real('frente_amplio', 'FA', 'Frente Amplio', '#E75480'),
  real('vox', 'VOX', 'Vox', '#63BE21'),
  real('salf', 'SALF', 'SALF', '#795548'),
  real('democracia21', 'D21', 'Democracia 21', '#F4C430'),
]

export function detail(overrides: Partial<DebateDetail> = {}): DebateDetail {
  return {
    debate: {
      id: DEBATE_ID,
      question: '¿Debe ampliarse el transporte público?',
      party_ids: ['p-alfa', 'p-beta'],
      status: 'created',
      status_reason: null,
      created_at: '2026-11-17T10:00:00Z',
      config: defaults,
    },
    participants: parties.slice(0, 2),
    rounds: [],
    interventions: [],
    costs: {
      total_eur: '0',
      by_agent: {},
      max_cost_eur: '1',
      remaining_eur: '1',
      actual_eur: '0',
      estimated_eur: '0',
      has_incomplete: false,
    },
    ...overrides,
  }
}

export function snapshot(
  seq: number,
  overrides: Partial<SnapshotEvent['payload']> = {},
): SnapshotEvent {
  return {
    type: 'debate.snapshot',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: { ...detail(), live_intervention: null, ...overrides },
  }
}

export function startedPayload(
  interventionId: string,
  partyId = 'p-alfa',
): InterventionStartedPayload {
  const speaker = parties.find((p) => p.id === partyId)!
  return {
    intervention_id: interventionId,
    party_id: partyId,
    acronym: speaker.acronym,
    display_name: speaker.spokesperson.display_name,
    round_number: 1,
    sequence: 0,
    kind: 'opening',
    reason: 'opening',
    addressed_by: null,
  }
}

export function started(
  seq: number,
  interventionId: string,
  partyId = 'p-alfa',
): ServerEvent {
  return {
    type: 'intervention.started',
    debate_id: DEBATE_ID,
    intervention_id: interventionId,
    seq,
    payload: startedPayload(interventionId, partyId),
  }
}

export function token(
  seq: number,
  interventionId: string,
  text: string,
): ServerEvent {
  return {
    type: 'intervention.token',
    debate_id: DEBATE_ID,
    intervention_id: interventionId,
    seq,
    payload: { text },
  }
}

export function intervention(
  id: string,
  content: string,
  overrides: Partial<Intervention> = {},
): Intervention {
  return {
    id,
    debate_id: DEBATE_ID,
    round_number: 1,
    sequence: 0,
    speaker_id: 'p-alfa',
    kind: 'opening',
    content,
    addressed_to: [],
    citations: [],
    evidence_status: null,
    invalid_citation_markers: [],
    created_at: '2026-11-17T10:01:00Z',
    truncated: false,
    event_seq: null,
    ...overrides,
  }
}

export function completed(seq: number, value: Intervention): ServerEvent {
  return {
    type: 'intervention.completed',
    debate_id: DEBATE_ID,
    intervention_id: value.id,
    seq,
    payload: { intervention: value },
  }
}

export function document(
  id: string,
  filename: string,
  overrides: Partial<DocumentOut> = {},
): DocumentOut {
  return {
    id,
    filename,
    party_id: null,
    source_type: 'reference',
    format: 'pdf',
    status: 'indexed',
    stale: false,
    error_code: null,
    error_message: null,
    page_count: 3,
    chunk_count: 7,
    embedding_space: 'multilingual-e5-small-384',
    ingested_at: '2026-11-17T09:00:00Z',
    updated_at: '2026-11-17T09:00:00Z',
    ...overrides,
  }
}

export function citation(
  chunkId: string,
  overrides: Partial<Citation> = {},
): Citation {
  return {
    document_id: 'doc-1',
    chunk_id: chunkId,
    filename: 'programa.pdf',
    page: 4,
    section: null,
    excerpt: 'Ampliaremos la red de autobuses urbanos.',
    ...overrides,
  }
}
