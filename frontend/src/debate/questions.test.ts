import { describe, expect, it } from 'vitest'
import type { DirectedQuestion } from '../api/types.ts'
import { directedQuestion } from '../test/fixtures.ts'
import {
  pendingQuestionCount,
  questionFor,
  questionStatusView,
} from './questions.ts'

describe('questionStatusView', () => {
  it('shows a pending question', () => {
    expect(questionStatusView(directedQuestion())).toEqual({
      status: 'pending',
      label: 'Pendiente de respuesta',
      detail: null,
      responseId: null,
    })
  })

  it('links an answered question to its response', () => {
    expect(
      questionStatusView(
        directedQuestion({
          status: 'answered',
          response_intervention_id: 'i-9',
        }),
      ),
    ).toEqual({
      status: 'answered',
      label: 'Respondida',
      detail: null,
      responseId: 'i-9',
    })
  })

  it.each([
    ['debate_stopped', 'el debate se detuvo'],
    ['debate_failed', 'el debate falló'],
    ['no_turns_left', 'no quedaban turnos'],
    ['something_new', 'sin motivo indicado'],
    [null, 'sin motivo indicado'],
  ])('explains a question cancelled with reason %s', (reason, detail) => {
    expect(
      questionStatusView(directedQuestion({ status: 'cancelled', reason })),
    ).toEqual({
      status: 'cancelled',
      label: 'Cancelada',
      detail,
      responseId: null,
    })
  })

  it('explains an unanswerable question without its code', () => {
    const view = questionStatusView(
      directedQuestion({ status: 'unanswerable', reason: 'no_turns_left' }),
    )
    expect(view).toEqual({
      status: 'unanswerable',
      label: 'Sin respuesta posible con los límites actuales del debate',
      detail: null,
      responseId: null,
    })
  })

  it('hides an unknown status instead of showing its code', () => {
    const unknown = {
      ...directedQuestion(),
      status: 'archived',
    } as unknown as DirectedQuestion
    expect(questionStatusView(unknown)).toBeNull()
  })
})

describe('questionFor and pendingQuestionCount', () => {
  const questions = [
    directedQuestion({ id: 1, moderator_intervention_id: 'm-1' }),
    directedQuestion({
      id: 2,
      moderator_intervention_id: 'm-2',
      status: 'answered',
      response_intervention_id: 'i-3',
    }),
    directedQuestion({ id: 3, moderator_intervention_id: 'm-3' }),
  ]

  it('finds the question of a moderator message', () => {
    expect(questionFor(questions, 'm-2')?.id).toBe(2)
    expect(questionFor(questions, 'm-9')).toBeNull()
  })

  it('counts the pending questions', () => {
    expect(pendingQuestionCount(questions)).toBe(2)
    expect(pendingQuestionCount([])).toBe(0)
  })
})
