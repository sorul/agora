import { useEffect, useRef } from 'react'
import { DebateStatusBar } from '../components/DebateStatusBar.tsx'
import { InterventionList } from '../components/InterventionList.tsx'
import { StopButton } from '../components/StopButton.tsx'
import {
  MAX_RECONNECT_ATTEMPTS,
  useDebateSocket,
} from '../debate/useDebateSocket.ts'
import { interventionViews } from '../debate/views.ts'

interface DebateContainerProps {
  debateId: string
}

export function DebateContainer({ debateId }: DebateContainerProps) {
  const { state, connection, reconnectAttempt, start, stop, retry } =
    useDebateSocket(debateId)
  const startSent = useRef(false)
  const status = state.debate?.status

  // A freshly created debate is started as soon as its snapshot arrives,
  // once per mount: a reconnect snapshot still `created` never re-sends it.
  useEffect(() => {
    if (connection === 'open' && status === 'created' && !startSent.current) {
      startSent.current = start()
    }
  }, [connection, status, start])

  const connectionAlert =
    connection === 'reconnecting'
      ? `Se perdió la conexión con el servidor. Reconectando (intento ${reconnectAttempt} de ${MAX_RECONNECT_ATTEMPTS})…`
      : connection === 'lost'
        ? 'No se pudo recuperar la conexión con el servidor.'
        : null
  const alert = state.error?.message ?? null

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
      {connectionAlert && (
        <div className="alert" role="alert">
          <p>{connectionAlert}</p>
          {connection === 'lost' && (
            <button type="button" onClick={retry}>
              Reintentar
            </button>
          )}
        </div>
      )}
      {alert && (
        <p className="alert" role="alert">
          {alert}
        </p>
      )}
    </section>
  )
}
