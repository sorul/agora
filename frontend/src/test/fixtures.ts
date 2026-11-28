import type {
  Challenge,
  Citation,
  DebateConfig,
  DebateDefaults,
  DebateDetail,
  DebateHistoryEntry,
  DebateHistoryPage,
  DebateStatus,
  DirectedQuestion,
  DocumentOut,
  Intervention,
  ModelProfile,
  Party,
  RepetitionFlag,
  RoundVerification,
  VerificationAttempt,
  VerificationEvidence,
  VerificationFinding,
  DebateAnalytics,
  GlobalAnalytics,
  SearchUsage,
  UsageTotals,
} from '../api/types.ts'
import type {
  CommandType,
  InterventionStartedPayload,
  ServerEvent,
  SnapshotEvent,
} from '../debate/protocol.ts'

export const DEBATE_ID = 'debate-1'

export const defaults: DebateConfig = {
  max_words_per_intervention: 300,
  max_cost_eur: '1',
  web_search_enabled: false,
  memory_recent_interventions: 10,
  fact_check_enabled: true,
}

export const debateDefaults: DebateDefaults = {
  ...defaults,
  pause_after_each_intervention: true,
  model: 'fake/debate',
}

// `GET /api/models`: the default profile first, one priced profile.
export const models: ModelProfile[] = [
  {
    id: 'fake/debate',
    label: 'Simulado (sin coste)',
    reasoning: false,
    min_words: 20,
    max_words: 2000,
    default_words: 300,
    price_in_eur_per_1k: null,
    price_out_eur_per_1k: null,
    default: true,
  },
  {
    id: 'gemini/gemini-flash-latest',
    label: 'Gemini Flash (recomendado)',
    reasoning: true,
    min_words: 60,
    max_words: 400,
    default_words: 200,
    price_in_eur_per_1k: '0.00028',
    price_out_eur_per_1k: '0.0023',
    default: false,
  },
]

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
      title: 'Debate 17/11/2026 10:00',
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
    verifications: [],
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

export function evidence(
  marker: string,
  overrides: Partial<VerificationEvidence> = {},
): VerificationEvidence {
  return {
    marker,
    document_id: 'doc-1',
    chunk_id: `doc-1:${marker}`,
    filename: 'programa.pdf',
    party_id: 'p-alfa',
    excerpt: 'Ampliaremos la red de autobuses urbanos.',
    relation: 'supports',
    ...overrides,
  }
}

export function finding(
  claimId: string,
  overrides: Partial<VerificationFinding> = {},
): VerificationFinding {
  return {
    claim_id: claimId,
    intervention_id: 'i-1',
    speaker_id: 'p-alfa',
    party_id: 'p-alfa',
    target_party_id: null,
    kind: 'factual',
    quote: 'Ampliaremos el autobús',
    text: 'Ampliaremos el autobús',
    status: 'supported',
    explanation: 'El programa recoge la ampliación.',
    uncertainty: 'low',
    from_cache: false,
    verified_at: '2026-11-17T10:05:00Z',
    evidence: [evidence('E1')],
    ...overrides,
  }
}

export function roundVerification(
  roundNumber: number,
  overrides: Partial<RoundVerification> = {},
): RoundVerification {
  return {
    round_number: roundNumber,
    status: 'completed',
    model: 'fake-model',
    error: null,
    claim_count: 1,
    cost_eur: '0.001',
    started_at: '2026-11-17T10:04:00Z',
    completed_at: '2026-11-17T10:05:00Z',
    findings: [finding(`c-${roundNumber}`)],
    ...overrides,
  }
}

export function verified(seq: number, value: RoundVerification): ServerEvent {
  return {
    type: 'round.verified',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: value,
  }
}

export function attempt(
  number: number,
  overrides: Partial<VerificationAttempt> = {},
): VerificationAttempt {
  return {
    attempt: number,
    status: 'failed',
    error: 'timeout',
    cost_eur: '0.0010',
    started_at: '2026-11-17T10:04:00Z',
    completed_at: '2026-11-17T10:05:00Z',
    ...overrides,
  }
}

export function statusEvent(
  seq: number,
  status: DebateStatus,
  reason: string | null = null,
  message: string | null = null,
): ServerEvent {
  return {
    type: 'debate.status',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: { status, reason, message },
  }
}

export function roundStarted(seq: number, roundNumber: number): ServerEvent {
  return {
    type: 'round.started',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: { round_number: roundNumber },
  }
}

export function errorEvent(
  seq: number | null,
  code: string,
  message: string,
  extra: { round_number?: number; error?: string } = {},
): ServerEvent {
  return {
    type: 'error',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: { code, message, ...extra },
  }
}

export function accepted(commandId: string, type: CommandType): ServerEvent {
  return {
    type: 'command.accepted',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq: null,
    payload: { command_id: commandId, type },
  }
}

export function rejected(
  commandId: string,
  type: CommandType,
  code: string,
  message: string,
): ServerEvent {
  return {
    type: 'command.rejected',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq: null,
    payload: { command_id: commandId, type, code, message },
  }
}

export function budgetUpdated(
  seq: number,
  values: {
    max_cost_eur: string
    previous_eur?: string
    committed_eur?: string
    remaining_eur?: string
    command_id?: string | null
  },
): ServerEvent {
  return {
    type: 'budget.updated',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: {
      previous_eur: '1',
      committed_eur: '0',
      remaining_eur: values.max_cost_eur,
      command_id: null,
      ...values,
    },
  }
}

export function cancelled(
  seq: number,
  interventionId: string,
  reason: string,
): ServerEvent {
  return {
    type: 'intervention.cancelled',
    debate_id: DEBATE_ID,
    intervention_id: interventionId,
    seq,
    payload: { reason },
  }
}

export function directedQuestion(
  overrides: Partial<DirectedQuestion> = {},
): DirectedQuestion {
  return {
    id: 1,
    moderator_intervention_id: 'm-1',
    target_party: 'p-beta',
    status: 'pending',
    response_intervention_id: null,
    reason: null,
    created_at: '2026-11-17T10:02:00Z',
    resolved_at: null,
    ...overrides,
  }
}

export function questionUpdated(
  seq: number,
  value: DirectedQuestion,
): ServerEvent {
  return {
    type: 'question.updated',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq,
    payload: value,
  }
}

export function challenge(
  id: number,
  overrides: Partial<Challenge> = {},
): Challenge {
  return {
    id,
    debate_id: DEBATE_ID,
    source_intervention_id: 'i-1',
    source_agent_id: 'p-alfa',
    target_agent_id: 'p-beta',
    target_intervention_id: null,
    kind: 'challenge',
    status: 'pending',
    round_number: 1,
    resolved_by_intervention_id: null,
    resolved_round: null,
    reason: null,
    created_at: '2026-11-17T10:02:00Z',
    resolved_at: null,
    ...overrides,
  }
}

export function challengeEvent(
  seq: number,
  value: Challenge,
): ServerEvent {
  return {
    type:
      value.status === 'pending' ? 'challenge.created' : 'challenge.resolved',
    debate_id: DEBATE_ID,
    intervention_id:
      value.resolved_by_intervention_id ?? value.source_intervention_id,
    seq,
    payload: value,
  }
}

export function repetitionFlag(
  overrides: Partial<RepetitionFlag> = {},
): RepetitionFlag {
  return {
    id: 1,
    kind: 'near_duplicate',
    speaker_id: 'p-alfa',
    compared_intervention_id: 'i-0',
    counterpart_id: null,
    challenge_id: null,
    after_topic_change: false,
    ngram_score: 0.7,
    embedding_score: null,
    reason: 'near duplicate of its intervention #0 (3-gram 0.70)',
    created_at: '2026-11-17T10:03:00Z',
    ...overrides,
  }
}

export function flagged(
  seq: number,
  interventionId: string,
  value: RepetitionFlag = repetitionFlag(),
): ServerEvent {
  return {
    type: 'intervention.flagged',
    debate_id: DEBATE_ID,
    intervention_id: interventionId,
    seq,
    payload: value,
  }
}

// One `GET /api/debates` entry: a stopped debate with every field set.
export function historyEntry(
  overrides: Partial<DebateHistoryEntry> = {},
): DebateHistoryEntry {
  return {
    id: DEBATE_ID,
    title: 'Movilidad urbana',
    question: '¿Debe ampliarse el transporte público?',
    party_ids: ['p-alfa', 'p-beta'],
    parties: [
      { id: 'p-alfa', name: 'Partido Alfa' },
      { id: 'p-beta', name: 'Partido Beta' },
    ],
    created_at: '2026-11-17T10:00:00Z',
    status: 'stopped',
    status_reason: null,
    completed_rounds: 3,
    intervention_count: 7,
    total_cost_eur: '0.0123',
    duration_seconds: 725,
    model: 'gemini/gemini-flash-latest',
    ...overrides,
  }
}

export function historyPage(
  items: DebateHistoryEntry[],
  overrides: Partial<DebateHistoryPage> = {},
): DebateHistoryPage {
  return { items, total: items.length, limit: 20, offset: 0, ...overrides }
}

// One analytics usage group; every field set, `overrides` win.
export function usage(overrides: Partial<UsageTotals> = {}): UsageTotals {
  return {
    calls: 4,
    reported_calls: 3,
    calls_without_reported_usage: 1,
    failed_or_cancelled_calls: 1,
    pending_calls: 0,
    cost_eur: '0.0200',
    reported_cost_eur: '0.0150',
    estimated_cost_eur: '0.0050',
    reported_input_tokens: 3000,
    reported_output_tokens: 600,
    estimated_input_tokens: 900,
    estimated_output_tokens: 200,
    avg_latency_ms: 812.4,
    ...overrides,
  }
}

const noSearch: SearchUsage = {
  requests: 0,
  failed_or_cancelled_requests: 0,
  pending_requests: 0,
  cost_eur: '0',
  by_provider: [],
}

// `GET /api/analytics`.
export function globalAnalytics(
  overrides: Partial<GlobalAnalytics> = {},
): GlobalAnalytics {
  return {
    usage: usage(),
    debates: 3,
    completed_debates: 2,
    avg_cost_per_completed_debate_eur: '0.0100',
    avg_duration_seconds: 725,
    completed_debates_without_duration: 0,
    by_model: [
      {
        provider: 'gemini',
        model: 'gemini/gemini-flash-latest',
        ...usage(),
      },
    ],
    by_role: [
      { role: 'intervention', ...usage({ cost_eur: '0.0150' }) },
      { role: 'fact_check', ...usage({ cost_eur: '0.0050' }) },
    ],
    search: {
      requests: 2,
      failed_or_cancelled_requests: 0,
      pending_requests: 0,
      cost_eur: '0.0100',
      by_provider: [{ provider: 'fake', requests: 2, cost_eur: '0.0100' }],
    },
    total_cost_eur: '0.0300',
    unavailable: [
      {
        metric: 'provider_billed_cost',
        reason: 'Provider invoices are not persisted.',
      },
    ],
    ...overrides,
  }
}

// `GET /api/debates/{id}/analytics`.
export function debateAnalytics(
  overrides: Partial<DebateAnalytics> = {},
): DebateAnalytics {
  return {
    debate_id: DEBATE_ID,
    status: 'stopped',
    duration_seconds: 725,
    usage: usage(),
    by_party: [
      { party_id: 'p-beta', ...usage({ cost_eur: '0.0040' }) },
      { party_id: 'p-alfa', ...usage({ cost_eur: '0.0060' }) },
    ],
    by_role: [
      { role: 'intervention', ...usage({ cost_eur: '0.0100' }) },
      { role: 'coordination', ...usage({ cost_eur: '0.0010' }) },
      { role: 'summary', ...usage({ cost_eur: '0.0020' }) },
      { role: 'claim_extraction', ...usage({ cost_eur: '0.0030' }) },
      { role: 'fact_check', ...usage({ cost_eur: '0.0040' }) },
    ],
    by_round: [{ round_number: 1, ...usage() }],
    retrieval: {
      queries: 5,
      avg_latency_ms: 42,
      passages_retrieved: 20,
      queries_without_results: 1,
      cache_lookups: 0,
      cache_hits: 0,
      cache_hit_rate: null,
    },
    verification: {
      attempts: 2,
      verdicts: 6,
      cache_hits: 1,
      cache_hit_rate: 0.5,
      extraction_cache_hits: 0,
    },
    coordination: {
      deterministic_selections: 6,
      llm_assisted_selections: 1,
      llm_fallbacks: 1,
      repetition_events: 2,
      repetition_by_kind: { exact: 1, near_duplicate: 1 },
      summaries_valid: 1,
      summaries_rejected: 0,
      interventions: 7,
      interventions_per_summary: 7,
    },
    search: noSearch,
    total_cost_eur: '0.0200',
    unavailable: [
      {
        metric: 'failed_vs_cancelled_split',
        reason: 'One ledger status.',
      },
    ],
    ...overrides,
  }
}
