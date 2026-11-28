import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DebateStatus } from '../api/types.ts'
import {
  type PendingControls,
  moderatorAvailability,
} from '../debate/controls.ts'
import type { CommandOutcome } from '../debate/debateReducer.ts'
import { parties } from '../test/fixtures.ts'
import { ModeratorControls } from './ModeratorControls.tsx'

afterEach(cleanup)

const IDLE: PendingControls = {
  lifecycle: null,
  message: false,
  topic: false,
  budget: false,
  decision: false,
}

function renderControls(
  status: DebateStatus,
  overrides: {
    reason?: string | null
    pending?: Partial<PendingControls>
    lastCommand?: CommandOutcome | null
    verifying?: boolean
  } = {},
) {
  const handlers = {
    onPause: vi.fn(),
    onResume: vi.fn(),
    onEndRound: vi.fn(),
    onStop: vi.fn(),
    onMessage: vi.fn(() => 'm-1'),
    onChangeTopic: vi.fn(() => 't-1'),
    onSetBudget: vi.fn(() => 'b-1'),
  }
  const props = {
    availability: moderatorAvailability(status, overrides.reason ?? null),
    pending: { ...IDLE, ...overrides.pending },
    participants: parties.slice(0, 2),
    budget: { maxCostEur: '1', committedEur: '0.4', remainingEur: '0.6' },
    lastCommand: overrides.lastCommand ?? null,
    verifying: overrides.verifying,
    ...handlers,
  }
  const view = render(<ModeratorControls {...props} />)
  return { ...handlers, props, view }
}

function button(name: string | RegExp) {
  return screen.getByRole('button', { name }) as HTMLButtonElement
}

describe('ModeratorControls lifecycle', () => {
  it('enables pause and stop while running, not resume', () => {
    const { onPause } = renderControls('running')

    expect(button('Pausar').disabled).toBe(false)
    expect(button('Reanudar').disabled).toBe(true)
    expect(button('Detener debate').disabled).toBe(false)

    fireEvent.click(button('Pausar'))
    expect(onPause).toHaveBeenCalledOnce()
  })

  it('ends the round while running or paused, never otherwise', () => {
    const running = renderControls('running')
    fireEvent.click(button('Terminar ronda'))
    expect(running.onEndRound).toHaveBeenCalledOnce()
    cleanup()

    const paused = renderControls('paused', { reason: 'auto_pause' })
    expect(button('Terminar ronda').disabled).toBe(false)
    fireEvent.click(button('Terminar ronda'))
    expect(paused.onEndRound).toHaveBeenCalledOnce()
    cleanup()

    for (const status of ['created', 'awaiting_verification', 'stopped'] as const) {
      renderControls(status)
      expect(button('Terminar ronda').disabled).toBe(true)
      cleanup()
    }
  })

  it('disables ending the round while a lifecycle command is pending', () => {
    renderControls('running', { pending: { lifecycle: 'end_round' } })

    expect(button('Terminar ronda').disabled).toBe(true)
    expect(screen.getByRole('status').textContent).toContain('Terminar la ronda')
  })

  it('enables resume while paused, not pause', () => {
    const { onResume } = renderControls('paused', { reason: 'moderator_pause' })

    expect(button('Pausar').disabled).toBe(true)
    fireEvent.click(button('Reanudar'))
    expect(onResume).toHaveBeenCalledOnce()
  })

  it('highlights resume after an automatic pause only', () => {
    const { props, view } = renderControls('paused', { reason: 'auto_pause' })
    expect(button('Reanudar').className).toBe('')

    view.rerender(<ModeratorControls {...props} autoPaused />)

    expect(button('Reanudar').className).toBe('resume-highlight')
  })

  it('cannot resume an interrupted debate with a checkpoint mismatch', () => {
    renderControls('interrupted', {
      reason: 'server_crash:checkpoint_mismatch',
    })

    expect(button('Reanudar').disabled).toBe(true)
    expect(button('Detener debate').disabled).toBe(false)
  })

  it('asks for confirmation before stopping', () => {
    const { onStop, onPause } = renderControls('running')

    fireEvent.click(button('Detener debate'))
    expect(onStop).not.toHaveBeenCalled()
    expect(screen.getByText(/no se podrá reanudar/)).toBeDefined()

    fireEvent.click(button('Cancelar'))
    expect(onStop).not.toHaveBeenCalled()

    fireEvent.click(button('Detener debate'))
    fireEvent.click(button('Confirmar: detener debate'))
    expect(onStop).toHaveBeenCalledOnce()
    expect(onPause).not.toHaveBeenCalled()
  })

  it('disables lifecycle buttons and says so while a command is pending', () => {
    renderControls('running', { pending: { lifecycle: 'pause' } })

    expect(button('Pausar').disabled).toBe(true)
    expect(button('Detener debate').disabled).toBe(true)
    expect(screen.getByRole('status').textContent).toMatch(
      /Enviando «Pausar»… esperando confirmación/,
    )
  })

  it('announces the outcome of the latest command', () => {
    renderControls('paused', {
      lastCommand: {
        commandId: 'c-1',
        type: 'pause',
        outcome: 'accepted',
        message: 'Confirmado por el servidor: Pausar.',
      },
    })

    expect(screen.getByRole('status').textContent).toBe(
      'Confirmado por el servidor: Pausar.',
    )
  })

  it('disables every control of a finished debate', () => {
    renderControls('finished')

    for (const name of ['Pausar', 'Reanudar', 'Detener debate', 'Cambiar tema']) {
      expect(button(name).disabled).toBe(true)
    }
    expect(button('Enviar mensaje').disabled).toBe(true)
    expect(button('Actualizar presupuesto').disabled).toBe(true)
  })
})

describe('ModeratorControls messages', () => {
  it('sends a message to everyone as a question by default', () => {
    const { onMessage } = renderControls('running')

    expect(button('Enviar mensaje').disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Mensaje del moderador'), {
      target: { value: '  ¿Cómo se financia?  ' },
    })
    fireEvent.click(button('Enviar mensaje'))

    expect(onMessage).toHaveBeenCalledWith({
      text: '¿Cómo se financia?',
      message_kind: 'question',
    })
  })

  it('offers only participating parties as recipients', () => {
    const { onMessage } = renderControls('paused')
    const recipient = screen.getByLabelText('Destinatario') as HTMLSelectElement

    expect([...recipient.options].map((o) => o.textContent)).toEqual([
      'Todos',
      'Partido Alfa (@PAL)',
      'Partido Beta (@PBE)',
    ])

    fireEvent.change(recipient, { target: { value: 'p-beta' } })
    fireEvent.change(screen.getByLabelText('Tipo de mensaje'), {
      target: { value: 'challenge' },
    })
    fireEvent.change(screen.getByLabelText('Mensaje del moderador'), {
      target: { value: 'Concrete la cifra.' },
    })
    // The chosen recipient is shown with its party color and name.
    expect(screen.getByText('→ Partido Beta')).toBeDefined()
    fireEvent.click(button('Enviar mensaje'))

    expect(onMessage).toHaveBeenCalledWith({
      text: 'Concrete la cifra.',
      addressed_to: 'p-beta',
      message_kind: 'challenge',
    })
  })

  it('keeps the text until the server accepts the message', () => {
    const { props, view } = renderControls('running')
    const field = screen.getByLabelText(
      'Mensaje del moderador',
    ) as HTMLTextAreaElement
    fireEvent.change(field, { target: { value: 'Hola' } })
    fireEvent.click(button('Enviar mensaje'))

    view.rerender(
      <ModeratorControls {...props} pending={{ ...IDLE, message: true }} />,
    )
    expect(field.value).toBe('Hola')
    expect(button('Enviar mensaje').disabled).toBe(true)

    view.rerender(
      <ModeratorControls
        {...props}
        lastCommand={{
          commandId: 'm-1',
          type: 'moderator_message',
          outcome: 'accepted',
          message: 'Confirmado por el servidor: Mensaje del moderador.',
        }}
      />,
    )
    expect(field.value).toBe('')
  })

  it('changes the topic', () => {
    const { onChangeTopic } = renderControls('running')

    fireEvent.change(screen.getByLabelText('Nuevo tema'), {
      target: { value: ' Vivienda ' },
    })
    fireEvent.click(button('Cambiar tema'))

    expect(onChangeTopic).toHaveBeenCalledWith('Vivienda')
  })
})

describe('ModeratorControls budget', () => {
  it('shows the budget, the committed spend and the remaining amount', () => {
    renderControls('running')

    const figures = screen.getByRole('group', { name: 'Presupuesto' })
    expect(figures.textContent).toMatch(/Presupuesto máximo1 €/)
    expect(figures.textContent).toMatch(/Gastado \(comprometido\)0,4 €/)
    expect(figures.textContent).toMatch(/Restante0,6 €/)
  })

  it('validates the new limit before sending it', () => {
    const { onSetBudget } = renderControls('paused', {
      reason: 'budget_exhausted',
    })
    const field = screen.getByLabelText('Nuevo presupuesto máximo (€)')

    fireEvent.change(field, { target: { value: '0,3' } })
    fireEvent.click(button('Actualizar presupuesto'))
    expect(onSetBudget).not.toHaveBeenCalled()
    expect(field.getAttribute('aria-invalid')).toBe('true')
    expect(screen.getByText(/comprometido \(0,4 €\)/)).toBeDefined()

    fireEvent.change(field, { target: { value: '2,5' } })
    fireEvent.click(button('Actualizar presupuesto'))
    expect(onSetBudget).toHaveBeenCalledWith(2.5)
    expect(field.getAttribute('aria-invalid')).toBe('false')
  })
  it('refuses an amount above the server cap', () => {
    const handlers = { onSetBudget: vi.fn(() => 'b-1') }
    render(
      <ModeratorControls
        availability={moderatorAvailability('paused', 'budget_exhausted')}
        pending={IDLE}
        participants={parties.slice(0, 2)}
        budget={{
          maxCostEur: '1',
          committedEur: '0.4',
          remainingEur: '0.6',
          capEur: '50',
        }}
        lastCommand={null}
        onPause={vi.fn()}
        onResume={vi.fn()}
        onEndRound={vi.fn()}
        onStop={vi.fn()}
        onMessage={vi.fn(() => 'm-1')}
        onChangeTopic={vi.fn(() => 't-1')}
        {...handlers}
      />,
    )
    const field = screen.getByLabelText('Nuevo presupuesto máximo (€)')

    fireEvent.change(field, { target: { value: '51' } })
    fireEvent.click(button('Actualizar presupuesto'))

    expect(handlers.onSetBudget).not.toHaveBeenCalled()
    expect(screen.getByText(/máximo permitido por el servidor/)).toBeDefined()
  })
})

describe('ModeratorControls end of round', () => {
  it('stays pressed and disabled while the closed round is verified', () => {
    const { onEndRound } = renderControls('running', { verifying: true })

    const endRound = button(/Terminar ronda/)
    expect(endRound.disabled).toBe(true)
    expect(endRound.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(endRound)
    expect(onEndRound).not.toHaveBeenCalled()
  })

  it('is released once the verification is over', () => {
    renderControls('paused', { verifying: false })

    const endRound = button(/Terminar ronda/)
    expect(endRound.disabled).toBe(false)
    expect(endRound.getAttribute('aria-pressed')).toBe('false')
  })
})
