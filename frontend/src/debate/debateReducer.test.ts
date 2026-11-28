import { describe, expect, it } from 'vitest'
import {
  DEBATE_ID,
  attempt,
  citation,
  completed,
  detail,
  finding,
  intervention,
  roundVerification,
  snapshot,
  started,
  startedPayload,
  statusEvent,
  token,
  verified,
  accepted,
  rejected,
  budgetUpdated,
  cancelled,
  directedQuestion,
  questionUpdated,
  challenge,
  challengeEvent,
  flagged,
  repetitionFlag,
} from '../test/fixtures.ts'
import type { DirectedQuestion } from '../api/types.ts'
import {
  type DebateState,
  debateReducer,
  initialDebateState,
} from './debateReducer.ts'
import type { CommandType, ServerEvent } from './protocol.ts'
import { contradictionViews, interventionViews } from './views.ts'

function apply(events: ServerEvent[], state = initialDebateState) {
  return events.reduce<DebateState>(
    (current, event) => debateReducer(current, { type: 'event', event }),
    state,
  )
}

describe('debateReducer', () => {
  it('loads the snapshot, its cursor and the live partial text', () => {
    const state = apply([
      snapshot(7, {
        interventions: [intervention('i-0', 'Hola.')],
        rounds: [
          {
            number: 1,
            status: 'running',
            started_at: '2026-11-17T10:00:00Z',
            ended_at: null,
          },
        ],
        live_intervention: {
          ...startedPayload('i-1', 'p-beta'),
          text: 'Buenos',
        },
      }),
    ])

    expect(state.cursor).toBe(7)
    expect(state.debate?.id).toBe(DEBATE_ID)
    expect(state.interventions.map((i) => i.id)).toEqual(['i-0'])
    expect(state.currentRound).toBe(1)
    expect(state.live['i-1']?.text).toBe('Buenos')
    expect(state.live['i-1']?.acronym).toBe('PBE')
  })

  it('keeps concurrent live interventions apart by id', () => {
    const loaded = apply([
      snapshot(3, {
        live_intervention: { ...startedPayload('i-1'), text: 'Uno' },
        live_interventions: [
          { ...startedPayload('i-1'), text: 'Uno' },
          { ...startedPayload('i-2', 'p-beta'), sequence: 1, text: 'Dos' },
        ],
      }),
    ])
    expect(Object.keys(loaded.live).sort()).toEqual(['i-1', 'i-2'])

    const state = apply(
      [
        started(4, 'i-3', 'p-alfa'),
        token(5, 'i-2', ' más'),
        token(6, 'i-1', ' y'),
        token(7, 'i-3', 'Tres'),
        completed(8, intervention('i-2', 'Dos más.')),
        cancelled(9, 'i-3', 'execution_failed'),
      ],
      loaded,
    )

    expect(state.live['i-1']?.text).toBe('Uno y')
    expect(state.live['i-2']).toBeUndefined()
    expect(state.live['i-3']).toBeUndefined()
    expect(state.interventions.map((i) => i.id)).toEqual(['i-2'])
    const views = interventionViews(state)
    const streaming = views.filter((v) => 'streaming' in v && v.streaming)
    expect(streaming.map((v) => v.id)).toEqual(['i-1'])
  })

  it('streams tokens into a live intervention until it completes', () => {
    const final = intervention('i-1', 'Buenos días.')
    const streaming = apply([
      snapshot(0),
      started(1, 'i-1'),
      token(2, 'i-1', 'Buenos'),
      token(3, 'i-1', ' días.'),
    ])

    expect(streaming.live['i-1']?.text).toBe('Buenos días.')

    const done = apply([completed(4, final)], streaming)

    expect(done.live).toEqual({})
    expect(done.interventions).toEqual([final])
    expect(done.cursor).toBe(4)
  })

  it('never mixes the tokens of two interventions', () => {
    const state = apply([
      snapshot(0),
      started(1, 'i-1', 'p-alfa'),
      started(2, 'i-2', 'p-beta'),
      token(3, 'i-1', 'uno '),
      token(4, 'i-2', 'dos '),
      token(5, 'i-1', 'tres'),
    ])

    expect(state.live['i-1']?.text).toBe('uno tres')
    expect(state.live['i-2']?.text).toBe('dos ')
  })

  it('discards the partial text of a cancelled intervention', () => {
    const state = apply([
      snapshot(0),
      started(1, 'i-1'),
      token(2, 'i-1', 'A medias'),
      {
        type: 'intervention.cancelled',
        debate_id: DEBATE_ID,
        intervention_id: 'i-1',
        seq: 3,
        payload: { reason: 'moderator_stop' },
      },
    ])

    expect(state.live).toEqual({})
    expect(state.interventions).toEqual([])
  })

  it('ignores events already covered by the snapshot or replayed', () => {
    const state = apply([
      snapshot(5, { live_intervention: null }),
      started(4, 'i-old'),
      token(5, 'i-old', 'viejo'),
      started(6, 'i-1'),
      token(7, 'i-1', 'nuevo'),
      token(7, 'i-1', 'nuevo'),
    ])

    expect(state.live['i-old']).toBeUndefined()
    expect(state.live['i-1']?.text).toBe('nuevo')
    expect(state.cursor).toBe(7)
  })

  it('ignores events received before any snapshot', () => {
    const state = apply([started(1, 'i-1')])

    expect(state).toEqual(initialDebateState)
  })

  it('does not duplicate an intervention completed twice', () => {
    const value = intervention('i-1', 'Texto.')
    const state = apply([
      snapshot(0, { interventions: [value] }),
      completed(1, value),
    ])

    expect(state.interventions).toHaveLength(1)
  })

  it('applies status, round and cost updates', () => {
    const state = apply([
      snapshot(0),
      {
        type: 'debate.status',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: 1,
        payload: { status: 'running', reason: null, message: null },
      },
      {
        type: 'round.started',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: 2,
        payload: { round_number: 1 },
      },
      {
        type: 'cost.updated',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: 3,
        payload: {
          total_eur: '0.0123',
          by_agent: { 'p-alfa': '0.0123' },
          remaining_eur: '0.9877',
          max_cost_eur: '1',
          actual_eur: '0.0123',
          estimated_eur: '0',
          has_incomplete: false,
        },
      },
      {
        type: 'round.completed',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: 4,
        payload: { round_number: 1, status: 'completed', reason: 'all_spoke' },
      },
      {
        type: 'debate.status',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: 5,
        payload: {
          status: 'paused',
          reason: 'budget_exhausted',
          message: 'Debate en pausa por presupuesto.',
        },
      },
    ])

    expect(state.debate?.status).toBe('paused')
    expect(state.debate?.status_reason).toBe('budget_exhausted')
    expect(state.statusMessage).toBe('Debate en pausa por presupuesto.')
    expect(state.currentRound).toBe(1)
    expect(state.rounds).toEqual([
      expect.objectContaining({ number: 1, status: 'completed' }),
    ])
    expect(state.costs?.total_eur).toBe('0.0123')
  })

  it('surfaces errors with a null seq without moving the cursor', () => {
    const state = apply([
      snapshot(3),
      {
        type: 'error',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: null,
        payload: { code: 'not_running', message: 'El debate no está en marcha.' },
      },
    ])

    expect(state.error?.message).toBe('El debate no está en marcha.')
    expect(state.cursor).toBe(3)
  })

  it('replaces the whole state on a fresh snapshot after reconnecting', () => {
    const before = apply([snapshot(0), started(1, 'i-1'), token(2, 'i-1', 'x')])
    const after = apply(
      [snapshot(10, { interventions: [intervention('i-1', 'x y')] })],
      before,
    )

    expect(after.cursor).toBe(10)
    expect(after.live).toEqual({})
    expect(after.interventions.map((i) => i.content)).toEqual(['x y'])
  })

  it('dismisses a noncritical error on request', () => {
    const state = apply([snapshot(3), notRunning()])

    const after = debateReducer(state, { type: 'dismissError' })

    expect(after.error).toBeNull()
    expect(after.cursor).toBe(3)
  })

  it('clears a noncritical error on the next status change', () => {
    const state = apply([
      snapshot(3),
      notRunning(),
      {
        type: 'debate.status',
        debate_id: DEBATE_ID,
        intervention_id: null,
        seq: 4,
        payload: { status: 'running', reason: null, message: null },
      },
    ])

    expect(state.error).toBeNull()
  })

  it('clears errors when a fresh snapshot arrives', () => {
    const state = apply([snapshot(3), notRunning(), snapshot(9)])

    expect(state.error).toBeNull()
  })

  it('keeps the truncated flag of a completed intervention', () => {
    const state = apply([
      snapshot(0),
      completed(1, intervention('i-1', 'Uno dos', { truncated: true })),
    ])

    expect(state.interventions[0]?.truncated).toBe(true)
  })
})

function notRunning(): ServerEvent {
  return {
    type: 'error',
    debate_id: DEBATE_ID,
    intervention_id: null,
    seq: null,
    payload: { code: 'not_running', message: 'El debate no está en marcha.' },
  }
}

describe('documentary interventions', () => {
  const grounded = intervention('i-1', 'Ampliaremos el autobús [F1] [F9].', {
    citations: [citation('doc-1:0001')],
    evidence_status: 'supported',
    invalid_citation_markers: ['[F9]'],
  })

  function documentary(seq: number) {
    return snapshot(seq, {
      debate: {
        ...detail().debate,
        status: 'running',
      },
    })
  }

  it('carries citations, evidence and invalid markers once completed', () => {
    const state = apply([
      documentary(1),
      started(2, 'i-1'),
      token(3, 'i-1', 'Ampliaremos'),
      completed(4, grounded),
      completed(4, grounded),
    ])

    expect(state.interventions).toEqual([grounded])
    const [view] = interventionViews(state)
    expect(view).toMatchObject({
      evidenceStatus: 'supported',
      citations: [citation('doc-1:0001')],
      invalidMarkers: ['[F9]'],
      streaming: false,
    })
  })

  it('streams documentary text live without citations yet', () => {
    const state = apply([
      documentary(1),
      started(2, 'i-1'),
      token(3, 'i-1', 'Según [F1]'),
    ])

    expect(interventionViews(state)).toMatchObject([
      {
        content: 'Según [F1]',
        evidenceStatus: null,
        citations: [],
        invalidMarkers: [],
        streaming: true,
      },
    ])
  })

  it('shows stored interventions without an evidence status as unknown', () => {
    const state = apply([snapshot(1, { interventions: [intervention('i-0', 'Hola.')] })])

    expect(interventionViews(state)[0]).toMatchObject({
      evidenceStatus: null,
      citations: [],
    })
  })
})

describe('debateReducer round verifications', () => {
  it('loads the verifications of the snapshot ordered by round', () => {
    const state = apply([
      snapshot(3, {
        verifications: [roundVerification(2), roundVerification(1)],
      }),
    ])

    expect(state.verifications.map((v) => v.round_number)).toEqual([1, 2])
  })

  it('treats a snapshot without verifications as none', () => {
    const payload = snapshot(3).payload as Partial<
      ReturnType<typeof snapshot>['payload']
    >
    delete payload.verifications
    const state = apply([
      { ...snapshot(3), payload: payload as ReturnType<typeof snapshot>['payload'] },
    ])

    expect(state.verifications).toEqual([])
  })

  it('upserts a round verification by round number', () => {
    const pending = roundVerification(1, { status: 'pending', findings: [] })
    const done = roundVerification(1, {
      findings: [finding('c-1'), finding('c-2', { status: 'contradicted' })],
    })
    const state = apply([
      snapshot(1, { verifications: [pending] }),
      verified(2, roundVerification(2)),
      verified(3, done),
    ])

    expect(state.cursor).toBe(3)
    expect(state.verifications.map((v) => v.round_number)).toEqual([1, 2])
    expect(state.verifications[0]).toEqual(done)
  })

  it('ignores replayed and out-of-order verification events', () => {
    const done = roundVerification(1)
    const stale = roundVerification(1, { status: 'pending', findings: [] })
    const state = apply([
      snapshot(1),
      verified(5, done),
      verified(5, done),
      verified(4, stale),
    ])

    expect(state.verifications).toEqual([done])
  })

  it('drops verification events already reflected in the snapshot', () => {
    const done = roundVerification(1)
    const state = apply([
      snapshot(8, { verifications: [done] }),
      verified(6, roundVerification(1, { status: 'failed', error: 'budget' })),
    ])

    expect(state.verifications).toEqual([done])
  })
})

describe('debateReducer verification failures', () => {
  it('moves to awaiting_verification with its reason and message', () => {
    const state = apply([
      snapshot(1, { debate: { ...detail().debate, status: 'running' } }),
      statusEvent(
        2,
        'awaiting_verification',
        'verification_failed',
        'La verificación falló.',
      ),
    ])

    expect(state.debate?.status).toBe('awaiting_verification')
    expect(state.debate?.status_reason).toBe('verification_failed')
    expect(state.statusMessage).toBe('La verificación falló.')
  })

  it('keeps the attempt and its history from round.verified', () => {
    const state = apply([
      snapshot(1),
      verified(
        2,
        roundVerification(1, {
          status: 'completed',
          attempt: 2,
          attempts: [attempt(1), attempt(2, { status: 'completed' })],
          cost_eur: '0.0020',
        }),
      ),
    ])

    expect(state.verifications[0].attempt).toBe(2)
    expect(state.verifications[0].attempts?.map((a) => a.status)).toEqual([
      'failed',
      'completed',
    ])
    expect(state.verifications[0].cost_eur).toBe('0.0020')
  })
})

function sent(state: DebateState, commandId: string, command: CommandType) {
  return debateReducer(state, { type: 'commandSent', commandId, command })
}

describe('debateReducer commands', () => {
  const runningState = () =>
    apply([
      snapshot(1, { debate: { ...detail().debate, status: 'running' } }),
    ])

  it('keeps a command pending until its ack, without moving the cursor', () => {
    const pending = sent(runningState(), 'c-1', 'pause')
    expect(pending.pendingCommands).toEqual({ 'c-1': 'pause' })

    // A status change alone does not settle the command.
    const pausing = apply([statusEvent(2, 'pausing', 'moderator_pause')], pending)
    expect(pausing.debate?.status).toBe('pausing')
    expect(pausing.pendingCommands).toEqual({ 'c-1': 'pause' })

    const done = apply([accepted('c-1', 'pause')], pausing)
    expect(done.pendingCommands).toEqual({})
    expect(done.cursor).toBe(2)
    expect(done.lastCommand).toMatchObject({
      commandId: 'c-1',
      type: 'pause',
      outcome: 'accepted',
    })
    expect(done.error).toBeNull()
  })

  it('shows a rejected command with its Spanish message', () => {
    const pending = sent(runningState(), 'c-2', 'resume')
    const state = apply(
      [rejected('c-2', 'resume', 'not_resumable', 'No se puede reanudar.')],
      pending,
    )

    expect(state.pendingCommands).toEqual({})
    expect(state.error).toEqual({
      code: 'not_resumable',
      message: 'No se puede reanudar.',
    })
    expect(state.lastCommand).toMatchObject({
      commandId: 'c-2',
      outcome: 'rejected',
      message: 'No se puede reanudar.',
    })
  })

  it('ignores a duplicate or unknown ack', () => {
    const done = apply([accepted('c-1', 'pause')], sent(runningState(), 'c-1', 'pause'))

    expect(apply([accepted('c-1', 'pause')], done)).toBe(done)
    expect(
      apply([rejected('c-9', 'stop', 'not_running', 'No está en marcha.')], done),
    ).toBe(done)
  })

  it('marks unacknowledged commands unknown when a snapshot rebuilds the state', () => {
    let state = apply(
      [
        completed(2, intervention('i-1', 'Hola.')),
        started(3, 'i-2', 'p-beta'),
      ],
      runningState(),
    )
    state = sent(sent(state, 'c-1', 'pause'), 'c-2', 'set_budget')

    const rebuilt = apply(
      [
        snapshot(9, {
          debate: { ...detail().debate, status: 'paused' },
          interventions: [
            intervention('i-1', 'Hola.'),
            intervention('i-1', 'Hola.'),
          ],
        }),
      ],
      state,
    )

    expect(rebuilt.pendingCommands).toEqual({})
    expect(rebuilt.lastCommand).toMatchObject({
      commandId: null,
      outcome: 'unknown',
    })
    expect(rebuilt.lastCommand?.message).toMatch(/2 órdenes/)
    expect(rebuilt.interventions.map((i) => i.id)).toEqual(['i-1'])
    expect(rebuilt.live).toEqual({})
    // A late ack from the old connection changes nothing.
    expect(apply([accepted('c-1', 'pause')], rebuilt)).toBe(rebuilt)
  })

  it('applies a budget change to the costs, the config and the history', () => {
    const state = apply(
      [
        budgetUpdated(2, {
          max_cost_eur: '2.5',
          previous_eur: '1',
          committed_eur: '0.4',
          remaining_eur: '2.1',
          command_id: 'c-3',
        }),
      ],
      runningState(),
    )

    expect(state.costs?.max_cost_eur).toBe('2.5')
    expect(state.costs?.remaining_eur).toBe('2.1')
    expect(state.debate?.config.max_cost_eur).toBe('2.5')
    expect(state.budgetChanges).toMatchObject([
      { previous_eur: '1', new_eur: '2.5', committed_eur: '0.4', command_id: 'c-3' },
    ])
    expect(state.cursor).toBe(2)
  })

  it('keeps the server cap and takes the live committed amount', () => {
    const base = apply([
      snapshot(1, {
        costs: {
          ...detail().costs,
          committed_eur: '0',
          max_budget_cap_eur: '100',
        },
      }),
    ])
    const costs = apply(
      [
        {
          type: 'cost.updated',
          debate_id: DEBATE_ID,
          intervention_id: 'i-1',
          seq: 2,
          payload: {
            ...detail().costs,
            total_eur: '0.4',
            committed_eur: '0.65',
            remaining_eur: '0.35',
          },
        },
      ],
      base,
    )
    expect(costs.costs?.committed_eur).toBe('0.65')
    expect(costs.costs?.max_budget_cap_eur).toBe('100')

    const budget = apply(
      [budgetUpdated(3, { max_cost_eur: '2', committed_eur: '0.7' })],
      costs,
    )
    expect(budget.costs?.committed_eur).toBe('0.7')
    expect(budget.costs?.max_budget_cap_eur).toBe('100')
  })

  it('loads the budget history from the snapshot', () => {
    const state = apply([
      snapshot(1, {
        budget_changes: [
          {
            previous_eur: '1',
            new_eur: '3',
            committed_eur: '0.2',
            command_id: 'c-1',
            created_at: '2026-11-17T10:00:00Z',
          },
        ],
      }),
    ])

    expect(state.budgetChanges.map((c) => c.new_eur)).toEqual(['3'])
  })
})

function resolved(
  seq: number,
  claimId: string,
  resolution: 'acknowledged' | 'corrected' = 'corrected',
): ServerEvent {
  return {
    type: 'claim.resolved',
    debate_id: DEBATE_ID,
    intervention_id: 'i-9',
    seq,
    payload: {
      claim_id: claimId,
      ref: 'V-aaaaaa',
      round_number: 1,
      speaker_id: 'p-alfa',
      resolution,
      resolved_by_intervention_id: 'i-9',
      resolved_at: '2026-11-17T10:20:00Z',
    },
  }
}

const contradicted = (id: string, overrides = {}) =>
  finding(id, { status: 'contradicted', resolution: 'open', ...overrides })

describe('debateReducer claim resolutions', () => {
  const base = () =>
    apply([
      snapshot(1, {
        verifications: [
          roundVerification(1, {
            findings: [contradicted('c-1', { ref: 'V-aaaaaa' }), finding('c-2')],
          }),
        ],
      }),
    ])

  it('updates the matching finding by claim id', () => {
    const state = apply([resolved(2, 'c-1')], base())
    const [first, second] = state.verifications[0].findings

    expect(first.resolution).toBe('corrected')
    expect(first.resolved_by_intervention_id).toBe('i-9')
    expect(first.resolved_at).toBe('2026-11-17T10:20:00Z')
    expect(second.resolution).toBeUndefined()
  })

  it('is idempotent on replay', () => {
    const once = apply([resolved(2, 'c-1')], base())

    expect(apply([resolved(2, 'c-1')], once)).toBe(once)
    expect(apply([resolved(3, 'c-1')], once).verifications).toEqual(
      once.verifications,
    )
  })

  it('ignores an unknown claim', () => {
    const state = base()

    expect(apply([resolved(2, 'c-x')], state).verifications).toBe(
      state.verifications,
    )
  })
})

describe('contradictionViews', () => {
  const state = (verifications: ReturnType<typeof roundVerification>[]) =>
    apply([
      snapshot(1, {
        debate: detail().debate,
        verifications,
      }),
    ])

  it('lists open and acknowledged contradictions of completed rounds', () => {
    const view = contradictionViews(
      state([
        roundVerification(1, {
          findings: [
            contradicted('c-1', { ref: 'V-111111' }),
            contradicted('c-2', {
              resolution: 'acknowledged',
              resolved_by_intervention_id: 'i-5',
            }),
            finding('c-3', { status: 'insufficient_evidence' }),
            finding('c-4', { status: 'supported' }),
          ],
        }),
      ]),
    )

    expect(view.pending.map((c) => [c.claimId, c.resolution])).toEqual([
      ['c-1', 'open'],
      ['c-2', 'acknowledged'],
    ])
    expect(view.pending[0]).toMatchObject({
      ref: 'V-111111',
      roundNumber: 1,
      party: { name: 'Partido Alfa' },
    })
    expect(view.corrected).toEqual([])
  })

  it('moves corrected contradictions apart', () => {
    const view = contradictionViews(
      state([
        roundVerification(1, {
          findings: [
            contradicted('c-1', {
              resolution: 'corrected',
              resolved_by_intervention_id: 'i-7',
            }),
          ],
        }),
      ]),
    )

    expect(view.pending).toEqual([])
    expect(view.corrected.map((c) => [c.claimId, c.resolvedBy])).toEqual([
      ['c-1', 'i-7'],
    ])
  })

  it('excludes rounds whose verification did not complete', () => {
    const view = contradictionViews(
      state(
        (['skipped', 'failed', 'pending', 'paused'] as const).map((status, i) =>
          roundVerification(i + 1, {
            status,
            findings: [contradicted(`c-${i}`)],
          }),
        ),
      ),
    )

    expect(view).toEqual({ pending: [], corrected: [] })
  })

  it('treats historical findings without resolution as open', () => {
    const view = contradictionViews(
      state([
        roundVerification(1, {
          findings: [finding('c-1', { status: 'contradicted' })],
        }),
      ]),
    )

    expect(view.pending.map((c) => [c.ref, c.resolution])).toEqual([
      [null, 'open'],
    ])
  })
})

describe('debateReducer moderator rows and topics', () => {
  const moderatorRow = (id: string, overrides = {}) =>
    intervention(id, '¿Cómo se financia?', {
      speaker_id: 'moderator',
      kind: 'moderator',
      sequence: 5,
      message_kind: 'challenge',
      addressed_to: ['p-beta'],
      refers_to_intervention_id: 'i-1',
      ...overrides,
    })

  it('takes the current topic from the snapshot, else the question', () => {
    expect(apply([snapshot(1)]).currentTopic).toBe(
      '¿Debe ampliarse el transporte público?',
    )
    expect(apply([snapshot(1, { current_topic: 'Vivienda' })]).currentTopic)
      .toBe('Vivienda')
  })

  it('follows topic changes announced live', () => {
    const state = apply([
      snapshot(1),
      completed(
        2,
        intervention('t-1', 'Vivienda', {
          speaker_id: 'moderator',
          kind: 'topic_change',
          sequence: 3,
        }),
      ),
    ])

    expect(state.currentTopic).toBe('Vivienda')
    expect(interventionViews(state)).toEqual([
      { role: 'topic', id: 't-1', roundNumber: 1, topic: 'Vivienda' },
    ])
  })

  it('maps a moderator message to its own view with the recipient', () => {
    const state = apply([snapshot(1), completed(2, moderatorRow('m-1'))])

    expect(interventionViews(state)).toEqual([
      {
        role: 'moderator',
        id: 'm-1',
        roundNumber: 1,
        content: '¿Cómo se financia?',
        messageKind: 'challenge',
        recipient: { name: 'Partido Beta', acronym: 'PBE', color: '#B3261E' },
        refersTo: 'i-1',
        // No directed question stored for it yet.
        question: null,
      },
    ])
  })

  it('addresses a message without recipient to everyone', () => {
    const state = apply([
      snapshot(1, {
        interventions: [
          moderatorRow('m-1', {
            addressed_to: [],
            message_kind: null,
            refers_to_intervention_id: null,
          }),
        ],
      }),
    ])

    expect(interventionViews(state)[0]).toMatchObject({
      role: 'moderator',
      recipient: null,
      messageKind: 'question',
      refersTo: null,
    })
  })

  it('removes a live turn cut by a moderator message', () => {
    const state = apply([
      snapshot(1, { debate: { ...detail().debate, status: 'running' } }),
      started(2, 'i-1'),
      token(3, 'i-1', 'Buenos'),
      cancelled(4, 'i-1', 'moderator_message'),
      completed(5, moderatorRow('m-1')),
    ])

    expect(state.live).toEqual({})
    expect(state.interventions.map((i) => i.id)).toEqual(['m-1'])
    expect(state.debate?.status).toBe('running')
  })
})

describe('debateReducer corrections', () => {
  it('lists the corrections of new interventions as views', () => {
    const state = apply([
      snapshot(1, {
        interventions: [
          intervention('i-2', 'Rectifico: el metro no es gratis.', {
            corrections: [
              { claim_id: 'c-1', ref: 'V-abc123', kind: 'corrected' },
            ],
          }),
        ],
      }),
    ])

    expect(interventionViews(state)[0]).toMatchObject({
      role: 'party',
      content: 'Rectifico: el metro no es gratis.',
      corrections: [{ claimId: 'c-1', ref: 'V-abc123', kind: 'corrected' }],
    })
  })

  it('adds a live resolution to the resolving intervention once', () => {
    const base = apply([
      snapshot(1, {
        verifications: [
          roundVerification(1, {
            findings: [finding('c-1', { status: 'contradicted', ref: 'V-aaaaaa' })],
          }),
        ],
      }),
      completed(2, intervention('i-9', 'Rectifico lo dicho.', { sequence: 4 })),
    ])
    const state = apply([resolved(3, 'c-1'), resolved(4, 'c-1')], base)

    expect(state.interventions[0].corrections).toEqual([
      { claim_id: 'c-1', ref: 'V-aaaaaa', kind: 'corrected' },
    ])
  })

  it('adds a recorded correction once, even without a resolution', () => {
    const recorded = (seq: number): ServerEvent => ({
      type: 'correction.recorded',
      debate_id: DEBATE_ID,
      intervention_id: 'i-9',
      seq,
      payload: {
        intervention_id: 'i-9',
        claim_id: 'c-1',
        ref: 'V-aaaaaa',
        kind: 'acknowledged',
      },
    })
    const base = apply([
      snapshot(1),
      completed(2, intervention('i-9', 'Reconozco el error.', { sequence: 4 })),
    ])
    const state = apply([recorded(3), recorded(4)], base)

    expect(state.interventions[0].corrections).toEqual([
      { claim_id: 'c-1', ref: 'V-aaaaaa', kind: 'acknowledged' },
    ])
    expect(interventionViews(state)[0]).toMatchObject({
      corrections: [{ claimId: 'c-1', ref: 'V-aaaaaa', kind: 'acknowledged' }],
    })
    // After `claim.resolved` for the same pair, nothing is repeated.
    const both = apply([resolved(3, 'c-1'), recorded(4)], base)
    expect(both.interventions[0].corrections).toHaveLength(1)
    // Already in the snapshot: unchanged.
    const fromSnapshot = apply(
      [
        snapshot(5, {
          interventions: [
            intervention('i-9', 'Reconozco el error.', {
              sequence: 4,
              corrections: [
                { claim_id: 'c-1', ref: 'V-aaaaaa', kind: 'acknowledged' },
              ],
            }),
          ],
        }),
        recorded(6),
      ],
    )
    expect(fromSnapshot.interventions[0].corrections).toHaveLength(1)
  })

  it('does not repeat as a chip a correction already shown as a marker', () => {
    const state = apply([
      snapshot(1, {
        interventions: [
          intervention('i-2', 'Me corrijo [RECTIFICO V-abc123].', {
            corrections: [
              { claim_id: 'c-1', ref: 'V-abc123', kind: 'corrected' },
            ],
          }),
        ],
      }),
    ])

    expect(interventionViews(state)[0]).toMatchObject({ corrections: [] })
  })

  describe('directed questions', () => {
    it('loads them from the snapshot, ordered and unique by id', () => {
      const state = apply([
        snapshot(1, {
          directed_questions: [
            directedQuestion({ id: 3, created_at: '2026-11-17T10:05:00Z' }),
            directedQuestion({ id: 1, created_at: '2026-11-17T10:02:00Z' }),
            directedQuestion({ id: 2, created_at: '2026-11-17T10:02:00Z' }),
            directedQuestion({ id: 1, status: 'answered' }),
          ],
        }),
      ])

      expect(state.directedQuestions.map((q) => q.id)).toEqual([1, 2, 3])
      expect(state.directedQuestions[0].status).toBe('pending')
    })

    it('starts empty for servers without directed questions', () => {
      expect(apply([snapshot(1)]).directedQuestions).toEqual([])
    })

    it('upserts question.updated by id', () => {
      const created = apply([
        snapshot(1),
        questionUpdated(2, directedQuestion({ id: 5 })),
      ])
      expect(created.directedQuestions).toEqual([directedQuestion({ id: 5 })])

      const answered = directedQuestion({
        id: 5,
        status: 'answered',
        response_intervention_id: 'i-7',
        resolved_at: '2026-11-17T10:09:00Z',
      })
      const state = apply(
        [
          questionUpdated(
            3,
            directedQuestion({ id: 4, created_at: '2026-11-17T10:00:00Z' }),
          ),
          questionUpdated(4, answered),
        ],
        created,
      )
      expect(state.directedQuestions.map((q) => q.id)).toEqual([4, 5])
      expect(state.directedQuestions[1]).toEqual(answered)
      // A replay already reflected by the cursor changes nothing.
      expect(apply([questionUpdated(4, directedQuestion({ id: 5 }))], state))
        .toBe(state)
    })

    it('replaces the questions on a later snapshot', () => {
      const stopped = directedQuestion({
        id: 5,
        status: 'cancelled',
        reason: 'debate_stopped',
      })
      const live = apply([
        snapshot(1),
        questionUpdated(2, directedQuestion({ id: 5 })),
      ])
      const state = apply(
        [
          snapshot(3, {
            directed_questions: [
              stopped,
            ],
          }),
        ],
        live,
      )
      expect(state.directedQuestions).toEqual([
        stopped,
      ])
    })

    it('keeps a question with an unknown status without failing', () => {
      const odd = {
        ...directedQuestion({ id: 8 }),
        status: 'archived',
      } as unknown as DirectedQuestion
      const state = apply([snapshot(1), questionUpdated(2, odd)])
      expect(state.directedQuestions).toEqual([odd])
    })
  })
})

describe('debateReducer challenges and repetition flags', () => {
  it('upserts challenges by id from live events', () => {
    const pending = challenge(1)
    const answered = challenge(1, {
      status: 'answered',
      resolved_by_intervention_id: 'i-2',
      resolved_round: 1,
    })
    const state = apply([
      snapshot(1),
      challengeEvent(2, pending),
      challengeEvent(3, challenge(2, { kind: 'question' })),
      challengeEvent(4, answered),
    ])
    expect(state.challenges).toEqual([
      answered,
      challenge(2, { kind: 'question' }),
    ])
  })

  it('merges loaded challenges without undoing a live resolution', () => {
    const answered = challenge(1, {
      status: 'answered',
      resolved_by_intervention_id: 'i-2',
    })
    const live = apply([snapshot(1), challengeEvent(2, answered)])
    const loaded = debateReducer(live, {
      type: 'challengesLoaded',
      debateId: 'debate-1',
      challenges: [challenge(1), challenge(3)],
    })
    expect(loaded.challenges.map((c) => [c.id, c.status])).toEqual([
      [1, 'answered'],
      [3, 'pending'],
    ])
    const ignored = debateReducer(live, {
      type: 'challengesLoaded',
      debateId: 'other',
      challenges: [challenge(9)],
    })
    expect(ignored).toBe(live)
  })

  it('keeps challenges across snapshots of the same debate', () => {
    const state = apply([
      snapshot(1),
      challengeEvent(2, challenge(1)),
      snapshot(5),
    ])
    expect(state.challenges).toHaveLength(1)
  })

  it('adds a repetition flag to its intervention once', () => {
    const flag = repetitionFlag({ kind: 'circular_exchange' })
    const state = apply([
      snapshot(1, { interventions: [intervention('i-1', 'Hola.')] }),
      flagged(2, 'i-1', flag),
      flagged(3, 'i-1', flag),
      flagged(4, 'missing', flag),
    ])
    expect(state.interventions[0].repetition_flags).toEqual([flag])
    expect(state.interventions[0].content).toBe('Hola.')
  })

  it('keeps the selection note of a live intervention', () => {
    const state = apply([
      snapshot(1),
      {
        ...started(2, 'i-1'),
        payload: {
          ...startedPayload('i-1'),
          selection_note: 'Réplica directa.',
        },
      } as ServerEvent,
    ])
    expect(state.live['i-1'].selection_note).toBe('Réplica directa.')
  })

  it('ignores unknown event types safely', () => {
    const state = apply([snapshot(1)])
    const next = debateReducer(state, {
      type: 'event',
      event: { type: 'something.new', seq: 2 } as unknown as ServerEvent,
    })
    // Only the cursor moves past the unknown event.
    expect({ ...next, cursor: state.cursor }).toEqual(state)
  })
})

describe('round verification placeholder', () => {
  const roundCompleted = (seq: number, reason = 'moderator_ended') =>
    ({
      type: 'round.completed',
      debate_id: DEBATE_ID,
      intervention_id: null,
      seq,
      payload: { round_number: 1, status: 'completed', reason },
    }) satisfies ServerEvent

  it('shows the round as verifying as soon as it is completed', () => {
    const state = apply([snapshot(0), roundCompleted(1)])

    expect(state.verifications).toEqual([
      expect.objectContaining({
        round_number: 1,
        status: 'pending',
        findings: [],
      }),
    ])
  })

  it('is replaced by the verification result', () => {
    const state = apply([
      snapshot(0),
      roundCompleted(1),
      verified(2, roundVerification(1)),
    ])

    expect(state.verifications).toEqual([
      expect.objectContaining({ round_number: 1, status: 'completed' }),
    ])
  })

  it('never replaces a verification already received', () => {
    const state = apply([
      snapshot(0),
      verified(1, roundVerification(1)),
      roundCompleted(2),
    ])

    expect(state.verifications).toEqual([
      expect.objectContaining({ round_number: 1, status: 'completed' }),
    ])
  })

  it('is not shown when fact-checking is off', () => {
    const base = detail()
    const state = apply([
      snapshot(0, {
        debate: { ...base.debate, config: { ...base.debate.config, fact_check_enabled: false } },
      }),
      roundCompleted(1),
    ])

    expect(state.verifications).toEqual([])
  })
})
