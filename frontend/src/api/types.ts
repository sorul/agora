// DTOs mirrored from `src/agora/api/schemas.py`.
// Money is always a decimal string in euros; datetimes are ISO 8601.

export type DebateStatus =
  | 'created'
  | 'running'
  // A moderator pause is cancelling the active generation.
  | 'pausing'
  // Reasons: `moderator_pause`, `auto_pause`, `moderator_ended`, `budget_exhausted`, `pricing_unavailable`.
  | 'paused'
  | 'stopped'
  | 'finished'
  | 'failed'
  // Left `running` by a crash; reconciled at server startup. Resumable
  // unless the reason contains `checkpoint_mismatch`.
  | 'interrupted'
  // A round verification failed; the moderator retries it or continues
  // without verifying. During a retry the debate is `running`.
  | 'awaiting_verification'

// `moderator` and `topic_change` are moderator rows (`speaker_id`
// `moderator`), never streamed.
export type InterventionKind =
  | 'opening'
  | 'reply'
  | 'moderator'
  | 'topic_change'

// Speaker id of moderator rows.
export const MODERATOR_SPEAKER_ID = 'moderator'

export type ModeratorMessageKind =
  | 'question'
  | 'clarification'
  | 'challenge'
  | 'instruction'

// A contradicted claim an intervention corrects or acknowledges in
// natural language.
export interface InterventionCorrection {
  claim_id: string
  ref: string
  kind: 'corrected' | 'acknowledged'
}

// Validated support of an intervention (every debate is documentary);
// `null` for moderator rows.
export type EvidenceStatus = 'supported' | 'unsupported' | 'no_evidence'

// A validated reference to a local passage. Citations are deduplicated
// in first-appearance order: `[F2]` is not necessarily the second one.
// `marker` is the `F<n>` the content uses for it: stored for new rows,
// inferred by the server for historical ones (`marker_inferred`), `null`
// or absent when unknown.
export interface Citation {
  document_id: string
  chunk_id: string
  filename: string
  page: number | null
  section: string | null
  excerpt: string
  marker?: string | null
  marker_inferred?: boolean
}

// Kind of an external web source (never implies the content is true).
export type SourceKind =
  | 'primary_source'
  | 'official_statistics'
  | 'legislation'
  | 'party_publication'
  | 'journalism'
  | 'opinion'
  | 'unknown'

// An external web source an intervention cited (`[W1]`.., per turn):
// never a local document. `published_date` is `null` when unknown;
// `excerpt` is the provider's sanitized snippet (untrusted).
export interface ExternalCitation {
  marker: string
  source_id: string
  url: string
  title: string | null
  publisher: string
  published_date: string | null
  retrieved_at: string
  excerpt: string
  source_kind: SourceKind | string
  origin: 'external'
}

// An external source stored with a debate, and whether the user added
// it to the local corpus.
export interface ExternalSourceOut {
  source_id: string
  url: string
  title: string | null
  publisher: string
  published_date: string | null
  retrieved_at: string
  excerpt: string
  source_kind: SourceKind | string
  promoted: boolean
  document_id: string | null
  // Agents whose searches returned it (party ids or `fact_checker`).
  retrieved_by?: string[]
  // Parties citing it in an intervention.
  cited_by?: string[]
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
  max_words_per_intervention: number
  max_cost_eur: string
  web_search_enabled: boolean
  memory_recent_interventions: number
  // Independent per-round fact-check.
  fact_check_enabled: boolean
  // Pause after each party intervention (reason `auto_pause`); absent on
  // older servers.
  pause_after_each_intervention?: boolean
  // Catalog id of the model every speaker uses; absent on older servers.
  model?: string | null
  // Summaries of the turns older than the recent window; absent on
  // older servers.
  memory_summary_enabled?: boolean
  // Round-1 openings stream at once; absent on older servers.
  parallel_openings?: boolean
}

// A model a new debate may choose (`GET /api/models`). Prices are EUR
// per 1000 tokens as decimal strings, `null` when unknown.
export interface ModelProfile {
  id: string
  label: string
  reasoning: boolean
  min_words: number
  max_words: number
  default_words: number
  price_in_eur_per_1k: string | null
  price_out_eur_per_1k: string | null
  default: boolean
}

// `GET /api/debates/defaults`.
export interface DebateDefaults extends DebateConfig {
  // Server cap on any budget (`AGORA_MAX_BUDGET_EUR`); absent on older
  // servers.
  max_budget_cap_eur?: string | null
  // Default model id; its profile sets `max_words_per_intervention`.
  model?: string | null
  // Whether a search provider is configured, so a new debate may set
  // `web_search_enabled` (Phase 6); absent on older servers.
  web_search_available?: boolean
}

export interface DebateConfigInput {
  max_words_per_intervention?: number
  max_cost_eur?: string
  fact_check_enabled?: boolean
  pause_after_each_intervention?: boolean
  model?: string
  memory_recent_interventions?: number
  memory_summary_enabled?: boolean
  parallel_openings?: boolean
  web_search_enabled?: boolean
}

export interface DebateCreateInput {
  question: string
  party_ids: string[]
  config: DebateConfigInput
}

export interface Debate {
  id: string
  // Defaults to the creation date; renamed with `PATCH /api/debates/{id}`.
  title: string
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
  // Party id of the speaker, or `moderator`.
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
  // Moderator messages only: `addressed_to` is `[]` (all) or one party.
  message_kind?: ModeratorMessageKind | null
  refers_to_intervention_id?: string | null
  // Empty for interventions stored before Phase 4, whose `content` may
  // still carry the `[RECTIFICO V-…]` markers.
  corrections?: InterventionCorrection[]
  // Repetition flags of a party turn (diagnostic; the text never
  // changes). REST/snapshot; live through `intervention.flagged`.
  // Absent before Phase 5.
  repetition_flags?: RepetitionFlag[]
  // Web search debates (Phase 6): external sources cited with `[Wn]`,
  // apart from the local `citations`. Absent before Phase 6.
  external_citations?: ExternalCitation[]
}

export type RepetitionKind =
  | 'exact'
  | 'near_duplicate'
  | 'circular_exchange'
  | 'repeated_challenge'

// Same fields as the `intervention.flagged` payload.
export interface RepetitionFlag {
  id: number | null
  kind: RepetitionKind
  speaker_id: string
  compared_intervention_id: string | null
  counterpart_id: string | null
  challenge_id: number | null
  after_topic_change: boolean
  ngram_score: number | null
  embedding_score: number | null
  // Deterministic English explanation (never the turn's text).
  reason: string
  created_at: string
}

export type ChallengeKind =
  | 'challenge'
  | 'question'
  | 'clarification'
  | 'reply_request'

export type ChallengeStatus = 'pending' | 'answered' | 'expired' | 'dropped'

// A direct challenge between parties: `GET /api/debates/{id}/challenges`
// entries and the `challenge.created` / `challenge.resolved` payloads.
export interface Challenge {
  id: number
  debate_id: string
  source_intervention_id: string
  source_agent_id: string
  target_agent_id: string
  target_intervention_id: string | null
  kind: ChallengeKind
  status: ChallengeStatus
  round_number: number
  resolved_by_intervention_id: string | null
  resolved_round: number | null
  reason: string | null
  created_at: string
  resolved_at: string | null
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
  // What the server counts against the limit: `total_eur`, or more while
  // a run has calls in flight (reservations). The lower bound of a new
  // budget; `remaining_eur` is computed from it. Absent on older servers.
  committed_eur?: string
  // Server cap on any budget (snapshot/REST only; kept across
  // `cost.updated`).
  max_budget_cap_eur?: string | null
}

export interface DebateDetail {
  debate: Debate
  participants: Party[]
  rounds: Round[]
  interventions: Intervention[]
  costs: Costs
  // One per verified round; `[]` for debates created before Phase 3.
  verifications: RoundVerification[]
  // Latest topic change, else the question. Absent before Phase 4.
  current_topic?: string | null
  // Moderator budget changes, oldest first.
  budget_changes?: BudgetChange[]
  // Directed moderator questions, oldest first. Absent before Phase 4.1.
  directed_questions?: DirectedQuestion[]
}

export type DirectedQuestionStatus =
  | 'pending'
  | 'answered'
  | 'cancelled'
  | 'unanswerable'

// One moderator message addressed to one party, with its outcome. Same
// shape as the `question.updated` event payload.
export interface DirectedQuestion {
  id: number
  moderator_intervention_id: string
  target_party: string
  status: DirectedQuestionStatus
  // The answering turn, once `answered`.
  response_intervention_id: string | null
  // `debate_stopped` | `debate_failed` | `no_turns_left` for terminal
  // outcomes; other values may appear.
  reason: string | null
  created_at: string
  resolved_at: string | null
}

// One accepted `set_budget`.
export interface BudgetChange {
  previous_eur: string
  new_eur: string
  committed_eur: string
  command_id: string | null
  created_at: string
}

// Independent fact-check of a round, mirrored from
// `src/agora/verification/report.py`. Kept apart from `EvidenceStatus`,
// which only validates citation markers.
export type RoundVerificationStatus =
  | 'pending'
  | 'completed'
  | 'failed'
  | 'paused'
  | 'cancelled'
  | 'not_applicable'
  // The moderator continued without verifying; never shown as verified.
  | 'skipped'

export type ClaimKind =
  | 'factual'
  | 'party_position'
  | 'prediction'
  | 'opinion'
  | 'rhetorical'

export type VerificationStatus =
  | 'supported'
  | 'contradicted'
  | 'insufficient_evidence'
  | 'not_verifiable'

export type Uncertainty = 'low' | 'medium' | 'high'

export type EvidenceRelation = 'supports' | 'contradicts' | 'context'

// Tracked for `contradicted` claims: the speaker acknowledged it
// (`[RECONOZCO V-…]`) or corrected it (`[RECTIFICO V-…]`).
export type ClaimResolution = 'open' | 'acknowledged' | 'corrected'

// Deterministic temporal warnings of a finding.
export type FindingFlag =
  | 'temporal_conflict'
  | 'undated_source'
  | 'multiple_versions'
  // Web search debates: the verdict rests only on external sources.
  | 'external_only'

export interface VerificationEvidence {
  // `E1`, `E2`… numbered per claim.
  marker: string
  document_id: string
  chunk_id: string
  filename: string
  party_id: string | null
  excerpt: string
  relation: EvidenceRelation
  // Snapshot of the document metadata at verification time.
  publication_date?: string | null
  document_version?: string | null
  // Phase 6; absent in older payloads (always local).
  origin?: 'local'
}

// An external source the fact-checker found itself (`W1`.. per claim).
export interface VerificationExternalEvidence extends ExternalCitation {
  relation: EvidenceRelation
}

export interface VerificationFinding {
  claim_id: string
  intervention_id: string
  speaker_id: string
  // Party responsible for the claim.
  party_id: string | null
  // Party whose position the claim describes (`party_position`).
  target_party_id: string | null
  kind: ClaimKind
  // Exact text of the intervention.
  quote: string
  // Normalized claim.
  text: string
  // `null` while unverified or when the verifier returned no verdict.
  status: VerificationStatus | null
  explanation: string | null
  uncertainty: Uncertainty | null
  from_cache: boolean
  verified_at: string | null
  evidence: VerificationEvidence[]
  // Phase 3.1 fields; absent in older payloads.
  // Stable short reference, e.g. `V-1a2b3c`.
  ref?: string
  round_number?: number
  resolution?: ClaimResolution
  resolved_by_intervention_id?: string | null
  resolved_at?: string | null
  flags?: FindingFlag[]
  // Web search debates (Phase 6); absent otherwise.
  external_evidence?: VerificationExternalEvidence[]
}

export interface RoundVerification {
  round_number: number
  status: RoundVerificationStatus
  model: string | null
  // Machine code, e.g. `invalid_output: claim_extraction`, `budget`.
  error: string | null
  claim_count: number
  cost_eur: string | null
  started_at: string
  completed_at: string | null
  findings: VerificationFinding[]
  // Current attempt (1-based); absent before Phase 3.1.
  attempt?: number
  // Oldest first; `[]` for historical and not applicable rounds.
  attempts?: VerificationAttempt[]
}

// One verification attempt of a round; `cost_eur` is `null` when the
// attempt was cut by a crash.
export interface VerificationAttempt {
  attempt: number
  status: RoundVerificationStatus
  error: string | null
  cost_eur: string | null
  started_at: string
  completed_at: string | null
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
  // Phase 3.1 metadata; `null` when unknown, never invented. Absent in
  // older payloads. Dates are `YYYY-MM-DD`.
  publication_date?: string | null
  effective_date?: string | null
  document_version?: string | null
  source_title?: string | null
  metadata_updated_at?: string | null
  // Documents sharing it (same source title and party) are versions of
  // one source.
  source_key?: string | null
  // Other versions only: dated oldest first, undated last.
  versions?: DocumentVersionOut[]
  // Some version is undated, or two share a date with different labels.
  version_ambiguity?: boolean
  // `web`: an external source the user promoted to the local corpus
  // (only its stored excerpt). Absent before Phase 6 (`upload`).
  origin?: 'upload' | 'web'
  origin_url?: string | null
}

export interface DocumentVersionOut {
  document_id: string
  filename: string
  publication_date: string | null
  document_version: string | null
}

export interface DocumentMetadata {
  publication_date: string | null
  effective_date: string | null
  document_version: string | null
  source_title: string | null
}

export type MetadataField = keyof DocumentMetadata

// Only the given fields change; an explicit `null` clears one.
export type DocumentMetadataPatch = Partial<DocumentMetadata>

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
  // Blank or omitted fields keep the stored values.
  metadata?: Partial<Record<MetadataField, string>>
}

// `GET /api/debates/{id}/diagnostics` (moderator diagnostics). Costs are
// decimal strings.
export interface AgentUsage {
  agent_id: string
  purpose: string
  system_agent: boolean
  calls: number
  incomplete_calls: number
  prompt_tokens: number
  completion_tokens: number
  cost_eur: string
  avg_latency_ms: number | null
}

export interface PurposeUsage {
  purpose: string
  calls: number
  prompt_tokens: number
  completion_tokens: number
  cost_eur: string
}

export interface CacheCounters {
  retrieval_searches: number
  retrieval_cache_hits: number
  verification_attempts: number
  verification_cache_hits: number
  extraction_cache_hits: number
}

export interface CoordinatorDecision {
  id: number
  ts: string
  round_number: number | null
  sequence: number | null
  selected: string | null
  reason: string | null
  rule: string | null
  eligible: string[]
  deferred: string[]
  ambiguity_signals: string[]
  llm_called: boolean
  llm_used: boolean
  fallback_reason: string | null
  note: string | null
}

export type DiagnosticWarningKind =
  | 'repetition'
  | 'challenge_expired'
  | 'challenge_dropped'
  | 'challenge_invalid_target'
  | 'coordinator_fallback'
  | 'budget_paused'
  | 'execution_failed'
  | 'openings_fallback'
  | 'memory_rejected'
  | 'verification_failed'
  | 'other'

export interface DiagnosticWarning {
  id: number
  ts: string
  kind: DiagnosticWarningKind
  round_number: number | null
  intervention_id: string | null
  agent_id: string | null
  reason: string | null
  detail: string | null
}

export interface DebateDiagnostics {
  debate_id: string
  usage: AgentUsage[]
  by_purpose: PurposeUsage[]
  total: PurposeUsage
  caches: CacheCounters
  // The latest `limit` of each, oldest first.
  decisions: CoordinatorDecision[]
  warnings: DiagnosticWarning[]
  limit: number
}

// `GET /api/debates`: one entry of the debate history. `name` is null
// for a party no longer in the catalog; `duration_seconds` is null while
// a round is still open.
export interface HistoryParty {
  id: string
  name: string | null
}

export interface DebateHistoryEntry {
  id: string
  title: string
  question: string
  party_ids: string[]
  parties: HistoryParty[]
  created_at: string
  status: DebateStatus
  status_reason: string | null
  completed_rounds: number
  intervention_count: number
  total_cost_eur: string
  duration_seconds: number | null
  model: string
}

export interface DebateHistoryPage {
  items: DebateHistoryEntry[]
  // Every match, not only this page.
  total: number
  limit: number
  offset: number
}

export type HistorySort = 'created_at' | 'duration' | 'cost'

export type SortOrder = 'asc' | 'desc'

// Filters of `GET /api/debates`; dates are local days (`YYYY-MM-DD`),
// several parties must all take part, several statuses match any.
export interface DebateHistoryQuery {
  q?: string
  partyIds?: string[]
  statuses?: DebateStatus[]
  createdFrom?: string
  createdTo?: string
  sort?: HistorySort
  order?: SortOrder
  limit?: number
  offset?: number
}

export type ExportFormat = 'markdown' | 'json'

// A downloaded export, named as the server suggests.
export interface ExportFile {
  blob: Blob
  filename: string
}

// `GET /api/analytics` and `GET /api/debates/{id}/analytics`. Amounts
// are decimal strings in euros. `usage` and its per-model, per-party and
// per-round groups cover LLM calls only; `search` the external web
// searches; `total_cost_eur` both. `reported_*` is `null` when no call
// of the group reported usage: it is never invented.
export interface UsageTotals {
  calls: number
  reported_calls: number
  calls_without_reported_usage: number
  failed_or_cancelled_calls: number
  pending_calls: number
  cost_eur: string
  reported_cost_eur: string | null
  estimated_cost_eur: string
  reported_input_tokens: number | null
  reported_output_tokens: number | null
  estimated_input_tokens: number
  estimated_output_tokens: number
  avg_latency_ms: number | null
  // Failed-or-cancelled calls split by why they ended (cancellations are
  // expected, never errors), and calls per end reason.
  failed_calls?: number
  cancelled_calls?: number
  end_reasons?: Record<string, number>
}

export interface RoleUsage extends UsageTotals {
  role: string
}

export interface PartyUsage extends UsageTotals {
  party_id: string
}

export interface RoundUsage extends UsageTotals {
  round_number: number
}

export interface ModelUsage extends UsageTotals {
  provider: string
  model: string
}

export interface SearchUsage {
  requests: number
  failed_or_cancelled_requests: number
  pending_requests: number
  cost_eur: string
  by_provider: { provider: string; requests: number; cost_eur: string }[]
}

// A metric without a persisted source; `reason` is English.
export interface UnavailableMetric {
  metric: string
  reason: string
}

export interface RetrievalMetrics {
  queries: number
  avg_latency_ms: number | null
  passages_retrieved: number
  queries_without_results: number
  cache_lookups: number
  cache_hits: number
  cache_hit_rate: number | null
}

export interface VerificationMetrics {
  attempts: number
  verdicts: number
  cache_hits: number
  cache_hit_rate: number | null
  extraction_cache_hits: number
}

export interface CoordinationMetrics {
  deterministic_selections: number
  llm_assisted_selections: number
  llm_fallbacks: number
  repetition_events: number
  repetition_by_kind: Record<string, number>
  summaries_valid: number
  summaries_rejected: number
  interventions: number
  interventions_per_summary: number | null
}

export interface GlobalAnalytics {
  usage: UsageTotals
  debates: number
  completed_debates: number
  avg_cost_per_completed_debate_eur: string | null
  avg_duration_seconds: number | null
  completed_debates_without_duration: number
  by_model: ModelUsage[]
  by_role: RoleUsage[]
  search: SearchUsage
  total_cost_eur: string
  unavailable: UnavailableMetric[]
}

export interface DebateAnalytics {
  debate_id: string
  status: string
  duration_seconds: number | null
  usage: UsageTotals
  by_party: PartyUsage[]
  by_role: RoleUsage[]
  by_round: RoundUsage[]
  retrieval: RetrievalMetrics
  verification: VerificationMetrics
  coordination: CoordinationMetrics
  search: SearchUsage
  total_cost_eur: string
  unavailable: UnavailableMetric[]
}

// `GET /api/settings`: one overridable, non-sensitive setting. `source`
// `env` entries are read-only (`locked_by_env`). Labels and descriptions
// come in Spanish from the server.
export type SettingType =
  | 'boolean'
  | 'integer'
  | 'number'
  | 'decimal'
  | 'choice'
  | 'model'
  | 'string'

export type SettingSource = 'default' | 'override' | 'env'

export type SettingValue = string | number | boolean | null

export interface SettingEntry {
  key: string
  group: 'application' | 'debate_defaults'
  section: string
  label: string
  description: string
  type: SettingType
  nullable: boolean
  value: SettingValue
  default: SettingValue
  source: SettingSource
  locked_by_env: boolean
  requires_restart: boolean
  pending_restart: boolean
  minimum?: number | string | null
  exclusive_minimum?: number | string | null
  maximum?: number | string | null
  exclusive_maximum?: number | string | null
  choices?: string[] | null
}

export interface SettingsPayload {
  application: SettingEntry[]
  debate_defaults: SettingEntry[]
}
