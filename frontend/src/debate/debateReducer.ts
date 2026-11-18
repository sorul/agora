// Pure state machine of a debate as seen by one WebSocket client.
//
// - A `debate.snapshot` replaces the whole state and sets the `cursor`.
// - Live events with `seq <= cursor` are already reflected and ignored.
// - Live text is keyed by intervention id, so streams never mix.
// - `intervention.cancelled` discards the partial text.
// - `intervention.completed` replaces the live text with the persisted
//   intervention.
// - A snapshot or a status change clears the latest error.
// - `round.verified` upserts the round's verification by round number;
//   replays and older events are dropped by the `seq` cursor.
// - `claim.resolved` updates the matching finding by claim id; applying
//   it twice gives the same state.
// - A verification decision (retry / skip) sent by the moderator stays
//   pending until the server answers with a status change, an error or a
//   snapshot, so it cannot be sent twice.

import type {
  Costs,
  Debate,
  Intervention,
  Party,
  Round,
  RoundVerification,
} from '../api/types.ts'
import type {
  LiveInterventionPayload,
  ServerEvent,
  VerificationDecision,
} from './protocol.ts'

export type LiveIntervention = LiveInterventionPayload

export interface DebateState {
  // `seq` of the latest applied event; `null` until the first snapshot.
  cursor: number | null
  debate: Debate | null
  participants: Party[]
  rounds: Round[]
  currentRound: number | null
  interventions: Intervention[]
  live: Record<string, LiveIntervention>
  costs: Costs | null
  // Independent fact-check per round, ordered by round number.
  verifications: RoundVerification[]
  // Spanish explanation of the latest status change, when the server sent one.
  statusMessage: string | null
  // Latest server or client error. Cleared by `dismissError`, by the next
  // snapshot and by the next status change (see `alerts.ts`).
  error: { code: string; message: string } | null
  // Decision written to the socket and not answered yet.
  decisionPending: VerificationDecision | null
}

export type DebateAction =
  | { type: 'event'; event: ServerEvent }
  | { type: 'error'; code: string; message: string }
  | { type: 'dismissError' }
  | { type: 'decisionSent'; decision: VerificationDecision }

export const initialDebateState: DebateState = {
  cursor: null,
  debate: null,
  participants: [],
  rounds: [],
  currentRound: null,
  interventions: [],
  live: {},
  costs: null,
  verifications: [],
  statusMessage: null,
  error: null,
  decisionPending: null,
}

export function debateReducer(
  state: DebateState,
  action: DebateAction,
): DebateState {
  if (action.type === 'error') {
    return {
      ...state,
      error: { code: action.code, message: action.message },
      decisionPending: null,
    }
  }
  if (action.type === 'decisionSent') {
    return { ...state, decisionPending: action.decision }
  }
  if (action.type === 'dismissError') {
    return state.error === null ? state : { ...state, error: null }
  }
  const { event } = action
  if (event.type === 'error') {
    const { code, message } = event.payload
    return { ...state, error: { code, message }, decisionPending: null }
  }
  if (event.type === 'debate.snapshot') {
    return fromSnapshot(event.payload, event.seq)
  }
  if (state.cursor === null || event.seq <= state.cursor) {
    return state
  }
  return { ...applyLive(state, event), cursor: event.seq }
}

function fromSnapshot(
  payload: Extract<ServerEvent, { type: 'debate.snapshot' }>['payload'],
  seq: number,
): DebateState {
  const live = payload.live_intervention
  return {
    ...initialDebateState,
    cursor: seq,
    debate: payload.debate,
    participants: payload.participants,
    rounds: payload.rounds,
    currentRound: latestRound(payload.rounds),
    interventions: sortInterventions(payload.interventions),
    live: live === null ? {} : { [live.intervention_id]: live },
    costs: payload.costs,
    // Absent in payloads from servers older than Phase 3.
    verifications: sortVerifications(payload.verifications ?? []),
  }
}

function applyLive(
  state: DebateState,
  event: Exclude<ServerEvent, { type: 'debate.snapshot' | 'error' }>,
): DebateState {
  switch (event.type) {
    case 'debate.status': {
      if (state.debate === null) {
        return state
      }
      const { status, reason, message } = event.payload
      return {
        ...state,
        debate: { ...state.debate, status, status_reason: reason },
        statusMessage: message,
        // The debate moved on, so an earlier command error is stale.
        error: null,
        decisionPending: null,
      }
    }
    case 'round.started': {
      const number = event.payload.round_number
      const round: Round = {
        number,
        status: 'running',
        started_at: new Date().toISOString(),
        ended_at: null,
      }
      return {
        ...state,
        rounds: [...state.rounds.filter((r) => r.number !== number), round],
        currentRound: number,
      }
    }
    case 'round.completed': {
      const { round_number: number, status } = event.payload
      return {
        ...state,
        rounds: state.rounds.map((r) =>
          r.number === number
            ? { ...r, status, ended_at: new Date().toISOString() }
            : r,
        ),
      }
    }
    case 'intervention.started': {
      const payload = event.payload
      return {
        ...state,
        live: {
          ...state.live,
          [payload.intervention_id]: { ...payload, text: '' },
        },
      }
    }
    case 'intervention.token': {
      const id = event.intervention_id
      const current = id === null ? undefined : state.live[id]
      if (current === undefined) {
        return state
      }
      return {
        ...state,
        live: {
          ...state.live,
          [current.intervention_id]: {
            ...current,
            text: current.text + event.payload.text,
          },
        },
      }
    }
    case 'intervention.completed': {
      const value = event.payload.intervention
      const known = state.interventions.some((i) => i.id === value.id)
      return {
        ...state,
        live: without(state.live, value.id),
        interventions: known
          ? state.interventions
          : sortInterventions([...state.interventions, value]),
      }
    }
    case 'intervention.cancelled': {
      const id = event.intervention_id
      return id === null ? state : { ...state, live: without(state.live, id) }
    }
    case 'round.verified': {
      const value = event.payload
      return {
        ...state,
        verifications: sortVerifications([
          ...state.verifications.filter(
            (v) => v.round_number !== value.round_number,
          ),
          value,
        ]),
      }
    }
    case 'claim.resolved': {
      const value = event.payload
      const known = state.verifications.some((v) =>
        v.findings.some((f) => f.claim_id === value.claim_id),
      )
      if (!known) {
        return state
      }
      return {
        ...state,
        verifications: state.verifications.map((v) => ({
          ...v,
          findings: v.findings.map((f) =>
            f.claim_id === value.claim_id
              ? {
                  ...f,
                  resolution: value.resolution,
                  resolved_by_intervention_id:
                    value.resolved_by_intervention_id,
                  resolved_at: value.resolved_at,
                }
              : f,
          ),
        })),
      }
    }
    case 'cost.updated':
      return { ...state, costs: event.payload }
  }
}

function without(
  live: Record<string, LiveIntervention>,
  id: string,
): Record<string, LiveIntervention> {
  if (!(id in live)) {
    return live
  }
  const rest = { ...live }
  delete rest[id]
  return rest
}

function latestRound(rounds: Round[]): number | null {
  return rounds.reduce<number | null>(
    (latest, r) => (latest === null || r.number > latest ? r.number : latest),
    null,
  )
}

function sortInterventions(values: Intervention[]): Intervention[] {
  return [...values].sort(
    (a, b) => a.round_number - b.round_number || a.sequence - b.sequence,
  )
}

function sortVerifications(values: RoundVerification[]): RoundVerification[] {
  return [...values].sort((a, b) => a.round_number - b.round_number)
}
