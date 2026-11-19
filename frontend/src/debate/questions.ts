// Maps directed moderator questions to what the moderator sees: a Spanish
// status line per directed message, never the server's codes.

import type {
  DirectedQuestion,
  DirectedQuestionStatus,
} from '../api/types.ts'
import {
  QUESTION_REASON_LABELS,
  QUESTION_REASON_UNKNOWN,
  QUESTION_STATUS_LABELS,
} from './labels.ts'

export interface QuestionStatusView {
  status: DirectedQuestionStatus
  label: string
  // Spanish reason of a cancellation; `null` otherwise.
  detail: string | null
  // The answering intervention, once answered.
  responseId: string | null
}

// `null` for a status this client does not know (newer server).
export function questionStatusView(
  question: DirectedQuestion,
): QuestionStatusView | null {
  const { status } = question
  if (!Object.hasOwn(QUESTION_STATUS_LABELS, status)) {
    return null
  }
  const reason = question.reason
  return {
    status,
    label: QUESTION_STATUS_LABELS[status],
    detail:
      status !== 'cancelled'
        ? null
        : reason !== null && Object.hasOwn(QUESTION_REASON_LABELS, reason)
          ? QUESTION_REASON_LABELS[reason]
          : QUESTION_REASON_UNKNOWN,
    responseId:
      status === 'answered' ? question.response_intervention_id : null,
  }
}

// The question created by a moderator message (the latest one, should
// there be several), or `null` for an undirected message.
export function questionFor(
  questions: DirectedQuestion[],
  moderatorInterventionId: string,
): DirectedQuestion | null {
  return (
    questions.findLast(
      (q) => q.moderator_intervention_id === moderatorInterventionId,
    ) ?? null
  )
}

export function pendingQuestionCount(questions: DirectedQuestion[]): number {
  return questions.filter((q) => q.status === 'pending').length
}
