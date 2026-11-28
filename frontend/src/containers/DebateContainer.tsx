import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ApiError,
  fetchModels,
  getChunk,
  listChallenges,
} from '../api/client.ts'
import type { Citation, ModelProfile } from '../api/types.ts'
import { DebateStatusBar } from '../components/DebateStatusBar.tsx'
import { InterventionList } from '../components/InterventionList.tsx'
import { PendingContradictions } from '../components/PendingContradictions.tsx'
import { PendingReplies } from '../components/PendingReplies.tsx'
import { DebateNotice } from '../components/DebateNotice.tsx'
import { ModeratorControls } from '../components/ModeratorControls.tsx'
import { debateAlerts } from '../debate/alerts.ts'
import { modelLabel } from '../debate/models.ts'
import { pendingQuestionCount } from '../debate/questions.ts'
import {
  isTerminal,
  moderatorAvailability,
  pendingControls,
} from '../debate/controls.ts'
import { useDebateSocket } from '../debate/useDebateSocket.ts'
import { DiagnosticsContainer } from './DiagnosticsContainer.tsx'
import { ExternalSourcesContainer } from './ExternalSourcesContainer.tsx'
import {
  type PassageState,
  awaitingRound,
  contradictionViews,
  interventionViews,
  pendingReplyViews,
  speakingParty,
  verificationViews,
} from '../debate/views.ts'

interface DebateContainerProps {
  debateId: string
  // Start a `created` debate as soon as it connects (a debate just made
  // in the setup). Off for debates opened from the history: they start
  // only from «Iniciar debate», and nothing ever resumes on its own.
  autoStart?: boolean
}

export function DebateContainer({
  debateId,
  autoStart = true,
}: DebateContainerProps) {
  const {
    state,
    connection,
    reconnectAttempt,
    start,
    stop,
    pause,
    resume,
    endRound,
    retryVerification,
    skipVerification,
    sendModeratorMessage,
    changeTopic,
    setBudget,
    retry,
    dismissError,
    loadChallenges,
  } = useDebateSocket(debateId)
  const startSent = useRef(false)
  const [startRequested, setStartRequested] = useState(false)
  const status = state.debate?.status
  const [passages, setPassages] = useState<Record<string, PassageState>>({})
  const modelId = state.debate?.config.model ?? null
  const [models, setModels] = useState<ModelProfile[]>([])

  // The catalog only names the model; without it the id is shown.
  useEffect(() => {
    if (modelId === null) return
    let active = true
    fetchModels().then(
      (listed) => {
        if (active && Array.isArray(listed)) setModels(listed)
      },
      () => {},
    )
    return () => {
      active = false
    }
  }, [modelId])

  // Cited passages are read from the local index only when expanded.
  const requestPassage = useCallback(async (citation: Citation) => {
    const key = citation.chunk_id
    const put = (value: PassageState) =>
      setPassages((current) => ({ ...current, [key]: value }))
    put({ status: 'loading' })
    try {
      put({
        status: 'loaded',
        chunk: await getChunk(citation.document_id, citation.chunk_id),
      })
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        put({ status: 'missing' })
      } else {
        put({
          status: 'failed',
          message:
            error instanceof ApiError
              ? error.messages.join(' ')
              : 'No se pudo cargar el fragmento.',
        })
      }
    }
  }, [])

  // Challenges are not in the snapshot: load them on every (re)connect;
  // live `challenge.*` events keep them current afterwards.
  useEffect(() => {
    if (connection !== 'open') return
    let active = true
    listChallenges(debateId).then(
      (listed) => {
        if (active && Array.isArray(listed)) loadChallenges(listed)
      },
      () => {},
    )
    return () => {
      active = false
    }
  }, [connection, debateId, loadChallenges])

  // A freshly created debate is started as soon as its snapshot arrives,
  // once per mount: a reconnect snapshot still `created` never re-sends it.
  // Any other status is left as it is: opening never resumes a debate.
  useEffect(() => {
    if (
      autoStart &&
      connection === 'open' &&
      status === 'created' &&
      !startSent.current
    ) {
      startSent.current = start()
    }
  }, [autoStart, connection, status, start])

  const startByHand = () => {
    if (startSent.current) return
    startSent.current = start()
    setStartRequested(startSent.current)
  }

  const pending = pendingControls(state.pendingCommands)
  const decisionRound = awaitingRound(state)
  const decision =
    decisionRound === null
      ? undefined
      : {
          roundNumber: decisionRound,
          controls: {
            pending: pending.decision,
            onRetry: retryVerification,
            onSkip: skipVerification,
          },
        }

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
          <h2 id="debate-title">{state.debate.title || state.debate.question}</h2>
          {state.debate.title && (
            <p className="debate-question">
              <span className="debate-question-label">Tema: </span>
              <span>{state.debate.question}</span>
            </p>
          )}
          <DebateNotice
            factCheck={state.debate.config.fact_check_enabled ?? false}
          />
          <DebateStatusBar
            status={state.debate.status}
            reason={state.debate.status_reason}
            message={state.statusMessage}
            currentRound={state.currentRound}
            costs={state.costs}
            participants={state.participants}
            currentTopic={
              state.currentTopic !== null &&
              state.currentTopic !== state.debate.question
                ? state.currentTopic
                : null
            }
            speaking={speakingParty(state)}
            model={modelId === null ? null : modelLabel(models, modelId)}
            webSearch={state.debate.config.web_search_enabled ?? false}
          />
          {state.verifications.length > 0 && (
            <PendingContradictions view={contradictionViews(state)} />
          )}
          <PendingReplies items={pendingReplyViews(state)} />
          <InterventionList
            items={interventionViews(state)}
            passages={passages}
            onRequestPassage={requestPassage}
            verifications={verificationViews(state)}
            decision={decision}
          />
          {state.debate.config.web_search_enabled && (
            <ExternalSourcesContainer
              debateId={debateId}
              participants={state.participants}
              refreshKey={state.costs?.total_eur ?? null}
            />
          )}
          <DiagnosticsContainer
            debateId={debateId}
            participants={state.participants}
            refreshKey={state.costs?.total_eur ?? null}
          />
          {!autoStart && state.debate.status === 'created' && (
            <div className="start-debate">
              <p className="hint">
                El debate está preparado. Nada se ejecuta hasta que lo inicies.
              </p>
              <button
                type="button"
                disabled={startRequested || connection !== 'open'}
                onClick={startByHand}
              >
                Iniciar debate
              </button>
            </div>
          )}
          {!isTerminal(state.debate.status) && (
            <ModeratorControls
              availability={moderatorAvailability(
                state.debate.status,
                state.debate.status_reason,
              )}
              pending={pending}
              autoPaused={
                state.debate.status === 'paused' &&
                state.debate.status_reason === 'auto_pause'
              }
              verifying={state.verifications.some(
                (v) => v.status === 'pending',
              )}
              participants={state.participants}
              budget={
                state.costs === null
                  ? null
                  : {
                      maxCostEur: state.costs.max_cost_eur,
                      committedEur:
                        state.costs.committed_eur ?? state.costs.total_eur,
                      remainingEur: state.costs.remaining_eur,
                      capEur: state.costs.max_budget_cap_eur ?? null,
                    }
              }
              lastCommand={state.lastCommand}
              onPause={pause}
              onResume={resume}
              onEndRound={endRound}
              onStop={stop}
              onMessage={sendModeratorMessage}
              onChangeTopic={changeTopic}
              onSetBudget={setBudget}
              pendingQuestions={pendingQuestionCount(state.directedQuestions)}
            />
          )}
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
