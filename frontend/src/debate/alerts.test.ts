import { describe, expect, it } from 'vitest'
import { debateAlerts } from './alerts.ts'

const none = { error: null, connection: 'open', reconnectAttempt: 0 } as const

describe('debateAlerts', () => {
  it('is empty while connected without errors', () => {
    expect(debateAlerts(none)).toEqual([])
  })

  it('reports reconnection progress as a connection alert', () => {
    const [alert] = debateAlerts({
      ...none,
      connection: 'reconnecting',
      reconnectAttempt: 3,
    })

    expect(alert).toMatchObject({
      kind: 'connection',
      dismissable: false,
      canRetry: false,
    })
    expect(alert?.message).toMatch(/intento 3 de 8/)
  })

  it('offers a retry once the connection is lost', () => {
    const [alert] = debateAlerts({ ...none, connection: 'lost' })

    expect(alert).toMatchObject({ kind: 'connection', canRetry: true })
  })

  it('treats a stop that was not sent as a connection error', () => {
    const [alert] = debateAlerts({
      ...none,
      error: { code: 'stop_not_sent', message: 'No se pudo enviar.' },
    })

    expect(alert).toMatchObject({ kind: 'connection', dismissable: false })
  })

  it('keeps an unknown debate as a blocking, non dismissable alert', () => {
    const [alert] = debateAlerts({
      ...none,
      connection: 'closed',
      error: { code: 'debate_not_found', message: 'El debate no existe.' },
    })

    expect(alert).toMatchObject({ kind: 'blocking', dismissable: false })
  })

  it.each(['not_running', 'already_running', 'invalid_message', 'not_startable'])(
    'lets the moderator dismiss %s',
    (code) => {
      const [alert] = debateAlerts({
        ...none,
        error: { code, message: 'Aviso.' },
      })

      expect(alert).toMatchObject({ kind: 'notice', dismissable: true })
    },
  )
})
