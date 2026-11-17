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

export interface Spokesperson {
  id: string
  display_name: string
  communication_style: string
  rhetorical_traits: string[]
}

export interface Party {
  id: string
  name: string
  acronym: string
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
  grounding_mode: string
  memory_recent_interventions: number
}

export interface DebateConfigInput {
  rounds?: number
  max_interventions_per_round?: number
  max_words_per_intervention?: number
  max_cost_eur?: string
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
  citations: Record<string, unknown>[]
  created_at: string
}

export interface Costs {
  total_eur: string
  by_agent: Record<string, string>
  max_cost_eur: string
  remaining_eur: string
}

export interface DebateDetail {
  debate: Debate
  participants: Party[]
  rounds: Round[]
  interventions: Intervention[]
  costs: Costs
}
