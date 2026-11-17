import { describe, expect, it } from 'vitest'
import {
  DEBATE_ID,
  completed,
  intervention,
  snapshot,
  started,
  startedPayload,
  token,
} from '../test/fixtures.ts'
import {
  type DebateState,
  debateReducer,
  initialDebateState,
} from './debateReducer.ts'
import type { ServerEvent } from './protocol.ts'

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
