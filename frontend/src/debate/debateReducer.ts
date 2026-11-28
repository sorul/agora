// Pure state machine of a debate as seen by one WebSocket client.
//
// - A `debate.snapshot` replaces the whole state and sets the `cursor`.
// - Live events with `seq <= cursor` are already reflected and ignored.
// - Live text is keyed by intervention id, so streams never mix (several
//   stream at once during parallel openings; a snapshot carries them all
//   in `live_interventions`).
// - `intervention.cancelled` discards the partial text.
// - `intervention.completed` replaces the live text with the persisted
//   intervention.
// - A snapshot or a status change clears the latest error.
// - `round.verified` upserts the round's verification by round number;
//   replays and older events are dropped by the `seq` cursor.
// - `claim.resolved` updates the matching finding by claim id; applying
//   it twice gives the same state.
// - A moderator command written to the socket stays pending, keyed by
//   its `command_id`, until its `command.accepted` / `command.rejected`
//   ack. Acks carry `seq: null` and never move the cursor; an ack for an
//   id that is not pending (a duplicate, or one from a previous
//   connection) is ignored. A status change never settles a command.
// - A snapshot (every reconnect) drops pending commands: their acks were
//   lost with the connection, so they are reported as unknown and the
//   snapshot shows their outcome.
// - `budget.updated` replaces the limit and the remaining budget.
// - The current topic is the snapshot's `current_topic` (else the
//   question) and follows live `topic_change` moderator rows.
// - `claim.resolved` also records the correction on the resolving
//   intervention (`corrections` arrive after `intervention.completed`).
// - `correction.recorded` adds a correction row to its intervention (also
//   when the resolution did not move); a correction already listed for the
//   same intervention and claim is never added twice.
// - `cost.updated` replaces the figures but keeps `max_budget_cap_eur`,
//   which only snapshots carry.
// - Directed questions come from the snapshot (which replaces them) and
//   `question.updated` replaces the entry with the same id; they stay
//   unique by id, ordered by `created_at` then id. Unknown statuses are
//   kept as received (the views decide what to show).
// - Direct challenges are not in the snapshot: they come from
//   `GET …/challenges` (`challengesLoaded`) and `challenge.created` /
//   `challenge.resolved`, unique by id. A settled challenge (answered,
//   expired, dropped) is final, so a loaded `pending` copy never undoes a
//   live resolution. A snapshot of the same debate keeps them.
// - `intervention.flagged` adds a repetition flag to its intervention
//   once (by flag id); the text never changes.
// - Unknown event types leave the state unchanged.

import type {
  BudgetChange,
  Challenge,
  Costs,
  Debate,
  DirectedQuestion,
  Intervention,
  InterventionCorrection,
  Party,
  RepetitionFlag,
  Round,
  RoundVerification,
} from '../api/types.ts'
import {
  commandAcceptedMessage,
  commandsUnknownMessage,
} from './labels.ts'
import type {
  CommandType,
  LiveInterventionPayload,
  ServerEvent,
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
  // Commands written to the socket and not acknowledged yet, by id.
  pendingCommands: Record<string, CommandType>
  // Outcome of the latest settled command (or of the commands lost with
  // a connection), announced to the moderator.
  lastCommand: CommandOutcome | null
  // Oldest first.
  budgetChanges: BudgetChange[]
  // Latest topic change, else the question; `null` before the snapshot.
  currentTopic: string | null
  // Oldest first, unique by id.
  directedQuestions: DirectedQuestion[]
  // Direct challenges between parties, by id, unique.
  challenges: Challenge[]
}

export interface CommandOutcome {
  // `null` for commands lost with the connection.
  commandId: string | null
  type: CommandType | null
  outcome: 'accepted' | 'rejected' | 'unknown'
  // Spanish.
  message: string
}

export type DebateAction =
  | { type: 'event'; event: ServerEvent }
  | { type: 'error'; code: string; message: string }
  | { type: 'dismissError' }
  | { type: 'commandSent'; commandId: string; command: CommandType }
  // `GET …/challenges` answered; ignored for another debate.
  | { type: 'challengesLoaded'; debateId: string; challenges: Challenge[] }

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
  pendingCommands: {},
  lastCommand: null,
  budgetChanges: [],
  currentTopic: null,
  directedQuestions: [],
  challenges: [],
}

export function debateReducer(
  state: DebateState,
  action: DebateAction,
): DebateState {
  if (action.type === 'error') {
    return { ...state, error: { code: action.code, message: action.message } }
  }
  if (action.type === 'commandSent') {
    return {
      ...state,
      pendingCommands: {
        ...state.pendingCommands,
        [action.commandId]: action.command,
      },
    }
  }
  if (action.type === 'challengesLoaded') {
    if (state.debate?.id !== action.debateId) {
      return state
    }
    return {
      ...state,
      challenges: mergeChallenges(state.challenges, action.challenges),
    }
  }
  if (action.type === 'dismissError') {
    return state.error === null ? state : { ...state, error: null }
  }
  const { event } = action
  if (event.type === 'error') {
    const { code, message } = event.payload
    return { ...state, error: { code, message } }
  }
  if (event.type === 'command.accepted' || event.type === 'command.rejected') {
    return settleCommand(state, event)
  }
  if (event.type === 'debate.snapshot') {
    return fromSnapshot(event.payload, event.seq, state)
  }
  if (state.cursor === null || event.seq <= state.cursor) {
    return state
  }
  return { ...applyLive(state, event), cursor: event.seq }
}

function settleCommand(
  state: DebateState,
  event: Extract<
    ServerEvent,
    { type: 'command.accepted' | 'command.rejected' }
  >,
): DebateState {
  const { command_id: commandId, type } = event.payload
  if (!(commandId in state.pendingCommands)) {
    return state
  }
  const pendingCommands = { ...state.pendingCommands }
  delete pendingCommands[commandId]
  if (event.type === 'command.accepted') {
    return {
      ...state,
      pendingCommands,
      lastCommand: {
        commandId,
        type,
        outcome: 'accepted',
        message: commandAcceptedMessage(type),
      },
    }
  }
  const { code, message } = event.payload
  return {
    ...state,
    pendingCommands,
    error: { code, message },
    lastCommand: { commandId, type, outcome: 'rejected', message },
  }
}

function fromSnapshot(
  payload: Extract<ServerEvent, { type: 'debate.snapshot' }>['payload'],
  seq: number,
  previous: DebateState,
): DebateState {
  const single = payload.live_intervention
  const lives = payload.live_interventions ?? (single === null ? [] : [single])
  const lost = Object.keys(previous.pendingCommands).length
  return {
    ...initialDebateState,
    lastCommand:
      lost === 0
        ? previous.lastCommand
        : {
            commandId: null,
            type: null,
            outcome: 'unknown',
            message: commandsUnknownMessage(lost),
          },
    cursor: seq,
    debate: payload.debate,
    participants: payload.participants,
    rounds: payload.rounds,
    currentRound: latestRound(payload.rounds),
    interventions: sortInterventions(payload.interventions),
    live: Object.fromEntries(lives.map((l) => [l.intervention_id, l])),
    costs: payload.costs,
    // Absent in payloads from servers older than Phase 3.
    verifications: sortVerifications(payload.verifications ?? []),
    budgetChanges: payload.budget_changes ?? [],
    currentTopic: payload.current_topic ?? payload.debate.question,
    directedQuestions: sortQuestions(payload.directed_questions ?? []),
    challenges:
      previous.debate?.id === payload.debate.id ? previous.challenges : [],
  }
}

function applyLive(
  state: DebateState,
  event: Exclude<
    ServerEvent,
    {
      type:
        | 'debate.snapshot'
        | 'error'
        | 'command.accepted'
        | 'command.rejected'
    }
  >,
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
      const now = new Date().toISOString()
      // The independent reviewer starts as soon as a round is completed:
      // show its block at once as verifying, replaced by `round.verified`.
      const verifying =
        status === 'completed' &&
        state.debate?.config.fact_check_enabled === true &&
        !state.verifications.some((v) => v.round_number === number)
      return {
        ...state,
        rounds: state.rounds.map((r) =>
          r.number === number ? { ...r, status, ended_at: now } : r,
        ),
        verifications: verifying
          ? sortVerifications([
              ...state.verifications,
              {
                round_number: number,
                status: 'pending',
                model: null,
                error: null,
                claim_count: 0,
                cost_eur: null,
                started_at: now,
                completed_at: null,
                findings: [],
              },
            ])
          : state.verifications,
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
        currentTopic:
          !known && value.kind === 'topic_change'
            ? value.content
            : state.currentTopic,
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
      const interventions =
        value.resolution === 'open'
          ? state.interventions
          : withCorrection(
              state.interventions,
              value.resolved_by_intervention_id,
              {
                claim_id: value.claim_id,
                ref: value.ref,
                kind: value.resolution,
              },
            )
      const known = state.verifications.some((v) =>
        v.findings.some((f) => f.claim_id === value.claim_id),
      )
      if (!known) {
        return interventions === state.interventions
          ? state
          : { ...state, interventions }
      }
      return {
        ...state,
        interventions,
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
      return {
        ...state,
        costs: {
          ...event.payload,
          max_budget_cap_eur:
            event.payload.max_budget_cap_eur ??
            state.costs?.max_budget_cap_eur,
        },
      }
    case 'correction.recorded': {
      const value = event.payload
      const interventions = withCorrection(
        state.interventions,
        value.intervention_id,
        { claim_id: value.claim_id, ref: value.ref, kind: value.kind },
      )
      return interventions === state.interventions
        ? state
        : { ...state, interventions }
    }
    case 'question.updated': {
      const value = event.payload
      return {
        ...state,
        directedQuestions: sortQuestions([
          ...state.directedQuestions.filter((q) => q.id !== value.id),
          value,
        ]),
      }
    }
    case 'challenge.created':
    case 'challenge.resolved':
      return {
        ...state,
        challenges: mergeChallenges(state.challenges, [event.payload]),
      }
    case 'intervention.flagged': {
      const id = event.intervention_id
      const interventions =
        id === null
          ? state.interventions
          : withFlag(state.interventions, id, event.payload)
      return interventions === state.interventions
        ? state
        : { ...state, interventions }
    }
    case 'budget.updated': {
      const value = event.payload
      const change: BudgetChange = {
        previous_eur: value.previous_eur,
        new_eur: value.max_cost_eur,
        committed_eur: value.committed_eur,
        command_id: value.command_id,
        created_at: new Date().toISOString(),
      }
      return {
        ...state,
        debate:
          state.debate === null
            ? null
            : {
                ...state.debate,
                config: {
                  ...state.debate.config,
                  max_cost_eur: value.max_cost_eur,
                },
              },
        costs:
          state.costs === null
            ? null
            : {
                ...state.costs,
                max_cost_eur: value.max_cost_eur,
                remaining_eur: value.remaining_eur,
                committed_eur: value.committed_eur,
              },
        budgetChanges: [...state.budgetChanges, change],
      }
    }
    default:
      return state
  }
}

// Unique by id, by id; a settled entry is never replaced by a pending one.
function mergeChallenges(
  current: Challenge[],
  incoming: Challenge[],
): Challenge[] {
  const byId = new Map(current.map((c) => [c.id, c]))
  for (const value of incoming) {
    const known = byId.get(value.id)
    if (known === undefined || known.status === 'pending') {
      byId.set(value.id, value)
    }
  }
  return [...byId.values()].sort((a, b) => a.id - b.id)
}

// The intervention gains the flag once (by id, else by kind and time).
function withFlag(
  interventions: Intervention[],
  interventionId: string,
  flag: RepetitionFlag,
): Intervention[] {
  const target = interventions.find((i) => i.id === interventionId)
  const same = (f: RepetitionFlag) =>
    flag.id === null
      ? f.kind === flag.kind && f.created_at === flag.created_at
      : f.id === flag.id
  if (target === undefined || (target.repetition_flags ?? []).some(same)) {
    return interventions
  }
  return interventions.map((i) =>
    i === target
      ? { ...i, repetition_flags: [...(i.repetition_flags ?? []), flag] }
      : i,
  )
}

// The intervention gains the correction once (by claim id).
function withCorrection(
  interventions: Intervention[],
  interventionId: string,
  correction: InterventionCorrection,
): Intervention[] {
  const target = interventions.find((i) => i.id === interventionId)
  if (
    target === undefined ||
    (target.corrections ?? []).some(
      (c) => c.claim_id === correction.claim_id,
    )
  ) {
    return interventions
  }
  return interventions.map((i) =>
    i === target
      ? { ...i, corrections: [...(i.corrections ?? []), correction] }
      : i,
  )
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

// Unique by id (the first one wins), in transcript order.
function sortInterventions(values: Intervention[]): Intervention[] {
  const unique = new Map<string, Intervention>()
  for (const value of values) {
    if (!unique.has(value.id)) unique.set(value.id, value)
  }
  return [...unique.values()].sort(
    (a, b) => a.round_number - b.round_number || a.sequence - b.sequence,
  )
}

function sortVerifications(values: RoundVerification[]): RoundVerification[] {
  return [...values].sort((a, b) => a.round_number - b.round_number)
}

// Unique by id (the first one wins), by creation time then id.
function sortQuestions(values: DirectedQuestion[]): DirectedQuestion[] {
  const unique = new Map<number, DirectedQuestion>()
  for (const value of values) {
    if (!unique.has(value.id)) unique.set(value.id, value)
  }
  return [...unique.values()].sort(
    (a, b) => a.created_at.localeCompare(b.created_at) || a.id - b.id,
  )
}
