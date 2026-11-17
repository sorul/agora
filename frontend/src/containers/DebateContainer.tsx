import { useEffect, useRef } from 'react'
import { DebateStatusBar } from '../components/DebateStatusBar.tsx'
import { InterventionList } from '../components/InterventionList.tsx'
import { StopButton } from '../components/StopButton.tsx'
import { debateAlerts } from '../debate/alerts.ts'
import { useDebateSocket } from '../debate/useDebateSocket.ts'
import { interventionViews } from '../debate/views.ts'

interface DebateContainerProps {
  debateId: string
}

export function DebateContainer({ debateId }: DebateContainerProps) {
  const {
    state,
    connection,
    reconnectAttempt,
    start,
    stop,
    retry,
    dismissError,
  } = useDebateSocket(debateId)
  const startSent = useRef(false)
  const status = state.debate?.status

  // A freshly created debate is started as soon as its snapshot arrives,
  // once per mount: a reconnect snapshot still `created` never re-sends it.
  useEffect(() => {
    if (connection === 'open' && status === 'created' && !startSent.current) {
      startSent.current = start()
    }
  }, [connection, status, start])

  const alerts = debateAlerts({
    error: state.error,
    connection,
    reconnectAttempt,
  })

  return (
    <section className="debate" aria-labelledby="debate-title">
      {state.debate === null ? (
        <p role="status">Conectando con el debate…</p>
      ) : (
        <>
          <h2 id="debate-title">{state.debate.question}</h2>
          <DebateStatusBar
            status={state.debate.status}
            reason={state.debate.status_reason}
            message={state.statusMessage}
            currentRound={state.currentRound}
            totalRounds={state.debate.config.rounds}
            costs={state.costs}
          />
          <StopButton status={state.debate.status} onStop={stop} />
          <InterventionList items={interventionViews(state)} />
        </>
      )}
      {alerts.map((alert) => (
        <div
          key={`${alert.kind}:${alert.message}`}
          className={`alert alert-${alert.kind}`}
          role="alert"
        >
          <p>{alert.message}</p>
          {alert.canRetry && (
            <button type="button" onClick={retry}>
              Reintentar
            </button>
          )}
          {alert.dismissable && (
            <button type="button" className="secondary" onClick={dismissError}>
              Cerrar
            </button>
          )}
        </div>
      ))}
    </section>
  )
}
