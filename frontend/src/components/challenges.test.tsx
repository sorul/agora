import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { debateReducer, initialDebateState } from '../debate/debateReducer.ts'
import type { DebateState } from '../debate/debateReducer.ts'
import type { ServerEvent } from '../debate/protocol.ts'
import {
  type InterventionView,
  interventionViews,
  pendingReplyViews,
} from '../debate/views.ts'
import {
  challenge,
  challengeEvent,
  flagged,
  intervention,
  repetitionFlag,
  snapshot,
  started,
  startedPayload,
} from '../test/fixtures.ts'
import { InterventionCard } from './InterventionCard.tsx'
import { PendingReplies } from './PendingReplies.tsx'

afterEach(cleanup)

function apply(events: ServerEvent[]): DebateState {
  return events.reduce<DebateState>(
    (current, event) => debateReducer(current, { type: 'event', event }),
    initialDebateState,
  )
}

function card(view: InterventionView) {
  const { id: _id, role: _role, ...props } = view
  return render(<InterventionCard {...props} />)
}

const turns = [
  intervention('i-1', '@PBE ¿Lo puede explicar?', { addressed_to: ['p-beta'] }),
  intervention('i-2', 'Claro, se lo explico.', {
    speaker_id: 'p-beta',
    sequence: 1,
  }),
]

describe('challenge chips and replies', () => {
  it('shows the challenges a turn raises with the target party', () => {
    const state = apply([
      snapshot(1, { interventions: turns }),
      challengeEvent(2, challenge(1, { kind: 'question' })),
      challengeEvent(3, challenge(2, { kind: 'reply_request' })),
    ])
    const [first] = interventionViews(state)
    card(first as InterventionView)

    const chips = screen.getByRole('list', { name: 'Interpelaciones' })
    const items = within(chips).getAllByRole('listitem')
    expect(items.map((i) => i.textContent)).toEqual([
      'Pregunta@PBE',
      'Petición de réplica@PBE',
    ])
    const badge = within(items[0]).getByText('@PBE')
    expect(badge.style.getPropertyValue('--party-color')).toBe('#B3261E')
    // The text is never altered.
    expect(screen.getByText(/¿Lo puede explicar\?/)).toBeTruthy()
  })

  it('links an answering turn to the challenge it answers', () => {
    const state = apply([
      snapshot(1, { interventions: turns }),
      challengeEvent(
        2,
        challenge(1, {
          status: 'answered',
          resolved_by_intervention_id: 'i-2',
        }),
      ),
    ])
    const second = interventionViews(state)[1] as InterventionView
    card(second)

    const link = screen.getByRole('link', { name: '@PAL' })
    expect(link.getAttribute('href')).toBe('#intervention-i-1')
    expect(link.closest('p')?.textContent).toBe('Responde a @PAL')
  })

  it('shows a discreet repetition badge with a Spanish tooltip', () => {
    const state = apply([
      snapshot(1, { interventions: turns }),
      flagged(
        2,
        'i-2',
        repetitionFlag({
          kind: 'circular_exchange',
          speaker_id: 'p-beta',
          counterpart_id: 'p-alfa',
          ngram_score: 0.62,
        }),
      ),
      flagged(3, 'i-1', repetitionFlag({ id: 2, kind: 'repeated_challenge' })),
    ])
    const [first, second] = interventionViews(state) as InterventionView[]
    card(second)
    const badge = screen.getByText('Intercambio circular')
    expect(badge.getAttribute('title')).toBe(
      'Repite el mismo intercambio con @PAL. (3-gramas 0,62)',
    )
    expect(screen.getByText('Claro, se lo explico.')).toBeTruthy()
    cleanup()
    card(first)
    expect(screen.getByText('Reto ya respondido')).toBeTruthy()
  })

  it('shows the coordinator note on a live turn', () => {
    const state = apply([
      snapshot(1),
      {
        ...started(2, 'i-9'),
        payload: { ...startedPayload('i-9'), selection_note: 'Desempate.' },
      } as ServerEvent,
    ])
    card(interventionViews(state)[0] as InterventionView)
    expect(screen.getByTitle('Nota del coordinador').textContent).toBe(
      'Desempate.',
    )
  })
})

describe('PendingReplies', () => {
  it('lists who owes a reply to whom and updates on resolution', () => {
    const pending = apply([
      snapshot(1, { interventions: turns }),
      challengeEvent(2, challenge(1)),
    ])
    const { rerender } = render(
      <PendingReplies items={pendingReplyViews(pending)} />,
    )
    const list = screen.getByRole('region', { name: 'Réplicas pendientes' })
    expect(within(list).getByRole('listitem').textContent).toBe(
      '@PBEdebe responder a@PALReto · Ronda 1',
    )

    const settled = debateReducer(pending, {
      type: 'event',
      event: challengeEvent(
        3,
        challenge(1, {
          status: 'answered',
          resolved_by_intervention_id: 'i-2',
        }),
      ),
    })
    rerender(<PendingReplies items={pendingReplyViews(settled)} />)
    expect(
      screen.queryByRole('region', { name: 'Réplicas pendientes' }),
    ).toBeNull()
  })
})
