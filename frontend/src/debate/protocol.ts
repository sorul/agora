// WebSocket protocol of `/ws/debates/{id}`, mirrored from
// `src/agora/api/routes/debate_socket.py` and
// `src/agora/orchestration/events.py`.

import type {
  ClaimResolution,
  Costs,
  DebateDetail,
  DebateStatus,
  Intervention,
  InterventionKind,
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
}

export interface LiveInterventionPayload extends InterventionStartedPayload {
  text: string
}

export interface SnapshotPayload extends DebateDetail {
  live_intervention: LiveInterventionPayload | null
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
export type RoundStartedEvent = Envelope<
  'round.started',
  { round_number: number }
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
export type InterventionCompletedEvent = Envelope<
  'intervention.completed',
  { intervention: Intervention }
>
export type InterventionCancelledEvent = Envelope<
  'intervention.cancelled',
  { reason: string }
>
export type CostUpdatedEvent = Envelope<'cost.updated', Costs>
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

// Replies to a client message carry `seq: null`.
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
  | ClaimResolvedEvent
  | ErrorEvent

export type ClientCommand =
  | { type: 'start' }
  | { type: 'stop' }
  // Only valid while the debate is `awaiting_verification`.
  | { type: 'retry_verification' }
  | { type: 'skip_verification' }

export type VerificationDecision = 'retry_verification' | 'skip_verification'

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
  'claim.resolved',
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
