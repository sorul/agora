import { describe, expect, it } from 'vitest'
import type { DebateStatus } from '../api/types.ts'
import {
  type ModeratorAvailability,
  moderatorAvailability,
  pendingControls,
  validateBudgetInput,
} from './controls.ts'

const NONE: ModeratorAvailability = {
  pause: false,
  endRound: false,
  resume: false,
  stop: false,
  message: false,
  topic: false,
  budget: false,
}

describe('moderatorAvailability', () => {
  it.each<[DebateStatus, string | null, Partial<ModeratorAvailability>]>([
    ['created', null, { budget: true }],
    [
      'running',
      null,
      {
        pause: true,
        endRound: true,
        stop: true,
        message: true,
        topic: true,
        budget: true,
      },
    ],
    ['pausing', 'moderator_pause', { stop: true, message: true, topic: true, budget: true }],
    [
      'paused',
      'moderator_pause',
      {
        resume: true,
        endRound: true,
        stop: true,
        message: true,
        topic: true,
        budget: true,
      },
    ],
    [
      'paused',
      'budget_exhausted',
      {
        resume: true,
        endRound: true,
        stop: true,
        message: true,
        topic: true,
        budget: true,
      },
    ],
    [
      'awaiting_verification',
      'verification_failed',
      { stop: true, message: true, topic: true, budget: true },
    ],
    [
      'interrupted',
      'server_crash',
      { resume: true, stop: true, message: true, topic: true, budget: true },
    ],
    [
      'interrupted',
      'server_crash:checkpoint_mismatch',
      { stop: true, message: true, topic: true, budget: true },
    ],
    ['stopped', 'moderator_stop', {}],
    ['finished', null, {}],
    ['failed', 'internal_error', {}],
  ])('maps %s (%s) to the allowed actions', (status, reason, allowed) => {
    expect(moderatorAvailability(status, reason)).toEqual({ ...NONE, ...allowed })
  })
})

describe('pendingControls', () => {
  it('groups pending commands by the control that sent them', () => {
    expect(
      pendingControls({ a: 'pause', b: 'set_budget', c: 'moderator_message' }),
    ).toEqual({
      lifecycle: 'pause',
      message: true,
      topic: false,
      budget: true,
      decision: false,
    })
    expect(pendingControls({ a: 'end_round' })).toMatchObject({
      lifecycle: 'end_round',
    })
    expect(pendingControls({ a: 'skip_verification' })).toMatchObject({
      lifecycle: null,
      decision: true,
    })
  })
})

describe('validateBudgetInput', () => {
  it('accepts a positive amount with a comma or a dot', () => {
    expect(validateBudgetInput('2,5', '0.4')).toEqual({ ok: true, value: 2.5 })
    expect(validateBudgetInput(' 3.1234 ', '0')).toEqual({
      ok: true,
      value: 3.1234,
    })
  })

  it('accepts exactly the committed amount', () => {
    expect(validateBudgetInput('0.4', '0.4000')).toEqual({ ok: true, value: 0.4 })
  })

  it.each([
    ['', /importe/],
    ['abc', /importe/],
    ['-1', /importe/],
    ['1e3', /importe/],
    ['0', /mayor que 0/],
    ['0,0000', /mayor que 0/],
    ['1.12345', /4 decimales/],
    ['0.3999', /comprometido \(0,4 €\)/],
  ])('rejects %j', (input, message) => {
    const result = validateBudgetInput(input, '0.4')
    expect(result.ok).toBe(false)
    expect(result.ok ? '' : result.message).toMatch(message)
  })
  it('rejects an amount above the server cap when it is known', () => {
    const above = validateBudgetInput('100,0001', '0', '100.0000')
    expect(above.ok).toBe(false)
    expect(above.ok ? '' : above.message).toMatch(
      /máximo permitido por el servidor \(100 €\)/,
    )
    expect(validateBudgetInput('100', '0', '100')).toEqual({
      ok: true,
      value: 100,
    })
    // Unknown cap: left to the server.
    expect(validateBudgetInput('5000', '0').ok).toBe(true)
  })

  it('uses the live committed amount as the lower bound', () => {
    // `costs.total_eur` 0.4 but 0.65 committed with a call in flight.
    const result = validateBudgetInput('0.5', '0.65')
    expect(result.ok ? '' : result.message).toMatch(/comprometido \(0,65 €\)/)
  })
})
