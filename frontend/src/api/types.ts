// DTOs mirrored from `src/agora/api/schemas.py`.
// Money is always a decimal string in euros; datetimes are ISO 8601.

export type DebateStatus =
  | 'created'
  | 'running'
  | 'paused'
  | 'stopped'
  | 'finished'
  | 'failed'
  // Left `running` by a crash; reconciled at server startup.
  | 'interrupted'

export type InterventionKind = 'opening' | 'reply' | 'moderator'

// `documentary` grounds interventions in the local indexed documents.
export type GroundingMode = 'simulation' | 'documentary'

// Validated support of a documentary intervention; `null` in simulation.
export type EvidenceStatus = 'supported' | 'unsupported' | 'no_evidence'

// A validated reference to a local passage. Citations are deduplicated
// in first-appearance order: `[F2]` is not necessarily the second one.
export interface Citation {
  document_id: string
  chunk_id: string
  filename: string
  page: number | null
  section: string | null
  excerpt: string
}

export interface Spokesperson {
  id: string
  display_name: string
  communication_style: string
  rhetorical_traits: string[]
}

export interface Party {
  id: string
  name: string
  // Mention handle, e.g. `FA` for `@FA`.
  acronym: string
  // Application-defined `#RRGGBB`, never official branding.
  color: string
  description: string
  is_fictional: boolean
  spokesperson: Spokesperson
}

export interface DebateConfig {
  rounds: number
  max_interventions_per_round: number
  max_words_per_intervention: number
  max_cost_eur: string
  web_search_enabled: boolean
  grounding_mode: GroundingMode
  memory_recent_interventions: number
}

// `GET /api/debates/defaults` also lists the selectable modes.
export interface DebateDefaults extends DebateConfig {
  grounding_modes: GroundingMode[]
}

export interface DebateConfigInput {
  rounds?: number
  max_interventions_per_round?: number
  max_words_per_intervention?: number
  max_cost_eur?: string
  grounding_mode?: GroundingMode
}

export interface DebateCreateInput {
  question: string
  party_ids: string[]
  config: DebateConfigInput
}

export interface Debate {
  id: string
  question: string
  party_ids: string[]
  status: DebateStatus
  status_reason: string | null
  created_at: string
  config: DebateConfig
}

export interface Round {
  number: number
  status: 'running' | 'completed' | 'cancelled'
  started_at: string
  ended_at: string | null
}

export interface Intervention {
  id: string
  debate_id: string
  round_number: number
  sequence: number
  // Party id of the speaker.
  speaker_id: string
  kind: InterventionKind
  content: string
  // Party ids mentioned with `@ACRONYM`.
  addressed_to: string[]
  citations: Citation[]
  evidence_status: EvidenceStatus | null
  // Cited markers that matched no retrieved passage, e.g. `[F9]`.
  invalid_citation_markers: string[]
  created_at: string
  // Cut at `max_words_per_intervention` while streaming.
  truncated: boolean
  // `seq` of its `intervention.completed` event (REST/snapshot only).
  event_seq?: number | null
}

// `total_eur` and `remaining_eur` count every recorded LLM call.
// `actual_eur` is confirmed by provider usage; `estimated_eur` covers
// calls without usage (estimated, interrupted or still pending).
export interface Costs {
  total_eur: string
  by_agent: Record<string, string>
  max_cost_eur: string
  remaining_eur: string
  actual_eur: string
  estimated_eur: string
  // Some call was interrupted (cancelled, failed or cut by a crash).
  has_incomplete: boolean
}

export interface DebateDetail {
  debate: Debate
  participants: Party[]
  rounds: Round[]
  interventions: Intervention[]
  costs: Costs
}

export type DocumentFormat = 'pdf' | 'txt' | 'markdown' | 'docx'

export type DocumentStatus = 'pending' | 'indexed' | 'failed' | 'stale'

export type SourceType = 'party_program' | 'reference'

export type DocumentErrorCode =
  | 'empty'
  | 'corrupted'
  | 'unsupported'
  | 'scanned'
  | 'too_large'
  | 'embedding_failed'
  | 'index_failed'

// A local document of the knowledge base.
export interface DocumentOut {
  id: string
  filename: string
  party_id: string | null
  source_type: SourceType
  format: DocumentFormat
  status: DocumentStatus
  // Embedded in another embedding space; needs a reindex.
  stale: boolean
  error_code: DocumentErrorCode | null
  // Spanish explanation of `error_code`.
  error_message: string | null
  page_count: number | null
  chunk_count: number
  embedding_space: string | null
  ingested_at: string
  updated_at: string
}

export type IngestAction = 'created' | 'updated' | 'unchanged' | 'failed'

export interface DocumentIngestOut {
  action: IngestAction
  document: DocumentOut
}

// One indexed passage of a document.
export interface ChunkOut {
  document_id: string
  chunk_id: string
  filename: string
  index: number
  page: number | null
  section: string | null
  text: string
}

export interface UploadOptions {
  partyId?: string
  sourceType?: SourceType
}
