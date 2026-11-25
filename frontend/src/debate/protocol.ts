// WebSocket protocol of `/ws/debates/{id}`, mirrored from
// `src/agora/api/routes/debate_socket.py` and
// `src/agora/orchestration/events.py`.

import type {
  Challenge,
  ChallengeKind,
  ClaimResolution,
  Costs,
  DebateDetail,
  DebateStatus,
  DirectedQuestion,
  Intervention,
  InterventionKind,
  ModeratorMessageKind,
  RepetitionFlag,
  RoundVerification,
} from '../api/types.ts'

export interface InterventionStartedPayload {
  intervention_id: string
  party_id: string
  acronym: string
  display_name: string
  round_number: number
  sequence: number
  kind: InterventionKind
  reason: string
  addressed_by: string | null
  // Hybrid coordinator: a short Spanish note on why this party was
  // chosen (only when the coordinator model broke a tie).
  selection_note?: string | null
}

export interface LiveInterventionPayload extends InterventionStartedPayload {
  text: string
}

export interface SnapshotPayload extends DebateDetail {
  live_intervention: LiveInterventionPayload | null
  // Every intervention being streamed (several during parallel
  // openings); absent in payloads from servers older than Phase 5.
  live_interventions?: LiveInterventionPayload[]
}

interface Envelope<Type extends string, Payload> {
  type: Type
  debate_id: string
  intervention_id: string | null
  seq: number
  payload: Payload
}

export type SnapshotEvent = Envelope<'debate.snapshot', SnapshotPayload>
export type StatusEvent = Envelope<
  'debate.status',
  { status: DebateStatus; reason: string | null; message: string | null }
>
// `resumed`: an open round reopened by a resume or a continuation.
export type RoundStartedEvent = Envelope<
  'round.started',
  { round_number: number; resumed?: boolean }
>
export type RoundCompletedEvent = Envelope<
  'round.completed',
  {
    round_number: number
    status: 'completed' | 'cancelled'
    reason: string | null
  }
>
// Same shape as each `DebateDetail.verifications` entry.
export type RoundVerifiedEvent = Envelope<'round.verified', RoundVerification>
export type InterventionStartedEvent = Envelope<
  'intervention.started',
  InterventionStartedPayload
>
export type InterventionTokenEvent = Envelope<
  'intervention.token',
  { text: string }
>
// `challenges`: those the turn created (Phase 5, challenge tracking on).
export type InterventionCompletedEvent = Envelope<
  'intervention.completed',
  {
    intervention: Intervention
    challenges?: { id: number; target_agent_id: string; kind: ChallengeKind }[]
  }
>
// `reason`: `moderator_stop`, `server_shutdown`, `moderator_pause` or
// `moderator_message` (a moderator message cut the turn; the debate stays
// `running`). The partial text is discarded.
export type InterventionCancelledEvent = Envelope<
  'intervention.cancelled',
  { reason: string }
>
export type CostUpdatedEvent = Envelope<'cost.updated', Costs>
// Decimal strings; the status does not change.
export type BudgetUpdatedEvent = Envelope<
  'budget.updated',
  {
    max_cost_eur: string
    previous_eur: string
    committed_eur: string
    remaining_eur: string
    command_id: string | null
  }
>
// A contradicted claim acknowledged or corrected by an intervention (the
// envelope's `intervention_id`).
export type ClaimResolvedEvent = Envelope<
  'claim.resolved',
  {
    claim_id: string
    ref: string
    round_number: number
    speaker_id: string
    resolution: ClaimResolution
    resolved_by_intervention_id: string
    resolved_at: string
  }
>

// A correction row stored for an intervention (the envelope's
// `intervention_id`), also when the claim's resolution did not move (a
// repeated rectification). Also present in later snapshots.
export type CorrectionRecordedEvent = Envelope<
  'correction.recorded',
  {
    intervention_id: string
    claim_id: string
    ref: string
    kind: 'acknowledged' | 'corrected'
  }
>

// A directed moderator question was stored or changed status; clients
// replace the entry by `id`. Also present in later snapshots.
export type QuestionUpdatedEvent = Envelope<
  'question.updated',
  DirectedQuestion
>

// A direct challenge stored or settled (answered, expired, dropped);
// clients replace the entry by `id`.
export type ChallengeCreatedEvent = Envelope<'challenge.created', Challenge>
export type ChallengeResolvedEvent = Envelope<'challenge.resolved', Challenge>

// A persisted party turn (the envelope's `intervention_id`) was flagged
// for repetition; its text never changes.
export type InterventionFlaggedEvent = Envelope<
  'intervention.flagged',
  RepetitionFlag
>

// Replies to one client carry `seq: null`: they are not bus events.
interface ReplyEnvelope<Type extends string, Payload> {
  type: Type
  debate_id: string
  intervention_id: string | null
  seq: null
  payload: Payload
}

// Sent to the sender after the command's effect is persisted. A duplicate
// `command_id` replays the stored ack.
export type CommandAcceptedEvent = ReplyEnvelope<
  'command.accepted',
  { command_id: string; type: CommandType }
>
// `message` is Spanish.
export type CommandRejectedEvent = ReplyEnvelope<
  'command.rejected',
  { command_id: string; type: CommandType; code: string; message: string }
>

// Replies to a legacy client message (without `command_id`) carry
// `seq: null`.
export interface ErrorEvent {
  type: 'error'
  debate_id: string
  intervention_id: string | null
  seq: number | null
  payload: {
    code: string
    message: string
    // Sent with `verification_failed`.
    round_number?: number
    error?: string
  }
}

export type ServerEvent =
  | SnapshotEvent
  | StatusEvent
  | RoundStartedEvent
  | RoundCompletedEvent
  | RoundVerifiedEvent
  | InterventionStartedEvent
  | InterventionTokenEvent
  | InterventionCompletedEvent
  | InterventionCancelledEvent
  | CostUpdatedEvent
  | BudgetUpdatedEvent
  | ClaimResolvedEvent
  | CorrectionRecordedEvent
  | QuestionUpdatedEvent
  | ChallengeCreatedEvent
  | ChallengeResolvedEvent
  | InterventionFlaggedEvent
  | CommandAcceptedEvent
  | CommandRejectedEvent
  | ErrorEvent

export interface ModeratorMessagePayload {
  text: string
  // One participating party id; omitted for every party.
  addressed_to?: string
  // `question` when omitted.
  message_kind?: ModeratorMessageKind
  refers_to_intervention_id?: string
}

export type CommandRequest =
  | { type: 'start' }
  | { type: 'stop' }
  | { type: 'pause' }
  | { type: 'resume' }
  // Closes the current round (valid while running or paused); its
  // verification runs and the next round starts.
  | { type: 'end_round' }
  // Only valid while the debate is `awaiting_verification`.
  | { type: 'retry_verification' }
  | { type: 'skip_verification' }
  | { type: 'moderator_message'; payload: ModeratorMessagePayload }
  | { type: 'change_topic'; payload: { topic: string } }
  // A JSON number: > 0, at most 4 decimals.
  | { type: 'set_budget'; payload: { max_cost_eur: number } }

export type CommandType = CommandRequest['type']

// What is written to the socket: `expected_status` makes the command
// conditional on the persisted status (`stale_command` otherwise).
export type ClientCommand = CommandRequest & {
  command_id: string
  expected_status?: DebateStatus
}

export type VerificationDecision = 'retry_verification' | 'skip_verification'

// 1-64 characters of `[A-Za-z0-9_-]`, as the server requires.
export function newCommandId(): string {
  const uuid = globalThis.crypto?.randomUUID
  if (typeof uuid === 'function') {
    return uuid.call(globalThis.crypto)
  }
  const random = Math.random().toString(36).slice(2, 14)
  return `c-${Date.now().toString(36)}-${random}`
}

// Close codes sent by the server.
export const NOT_FOUND_CLOSE_CODE = 4404
export const SLOW_CLIENT_CLOSE_CODE = 1013

const SERVER_EVENT_TYPES = new Set<string>([
  'debate.snapshot',
  'debate.status',
  'round.started',
  'round.completed',
  'round.verified',
  'intervention.started',
  'intervention.token',
  'intervention.completed',
  'intervention.cancelled',
  'cost.updated',
  'budget.updated',
  'claim.resolved',
  'correction.recorded',
  'question.updated',
  'challenge.created',
  'challenge.resolved',
  'intervention.flagged',
  'command.accepted',
  'command.rejected',
  'error',
])

export function parseServerEvent(raw: string): ServerEvent | null {
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    return null
  }
  if (typeof data !== 'object' || data === null) {
    return null
  }
  const { type } = data as { type?: unknown }
  if (typeof type !== 'string' || !SERVER_EVENT_TYPES.has(type)) {
    return null
  }
  return data as ServerEvent
}
