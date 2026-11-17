import { useEffect, useRef } from 'react'
import { DebateStatusBar } from '../components/DebateStatusBar.tsx'
import { InterventionList } from '../components/InterventionList.tsx'
import { StopButton } from '../components/StopButton.tsx'
import type { DebateStatus } from '../api/types.ts'
import { useDebateSocket } from '../debate/useDebateSocket.ts'
import { interventionViews } from '../debate/views.ts'

interface DebateContainerProps {
  debateId: string
}

const TERMINAL: DebateStatus[] = ['stopped', 'finished', 'failed']

export function DebateContainer({ debateId }: DebateContainerProps) {
  const { state, connection, start, stop } = useDebateSocket(debateId)
  const startSent = useRef(false)
  const status = state.debate?.status

  // A freshly created debate is started as soon as its snapshot arrives.
  useEffect(() => {
    if (connection === 'open' && status === 'created' && !startSent.current) {
      startSent.current = true
      start()
    }
  }, [connection, status, start])

  const lostConnection =
    connection === 'closed' && (status === undefined || !TERMINAL.includes(status))
  const alert =
    state.error?.message ??
    (lostConnection
      ? 'Se perdió la conexión con el servidor. Recarga la página para volver a conectar.'
      : null)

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
      {alert && (
        <p className="alert" role="alert">
          {alert}
        </p>
      )}
    </section>
  )
}
