// Connects to `/ws/debates/{id}` and feeds the debate reducer.
//
// Reconnection model:
// - Any unexpected close or error schedules a reconnect with a bounded,
//   deterministic exponential backoff (`reconnectDelay`). After
//   `MAX_RECONNECT_ATTEMPTS` consecutive failures the connection is `lost`
//   until the moderator calls `retry`.
// - The backoff resets once a socket delivers its `debate.snapshot`; only
//   then is the connection `open` (in sync with the server).
// - Every reconnect yields a fresh snapshot that replaces the state and
//   sets the cursor; the reducer drops live events with `seq <= cursor`,
//   so nothing is duplicated.
// - Exactly one socket is live: a replaced socket has its listeners
//   detached and its events ignored.
// - No retry after an intentional close (unmount, another debate), after
//   4404 (unknown debate) or once the debate reached a terminal status
//   (`interrupted` is not terminal: it can be resumed).
//
// Commands:
// - Every command carries a fresh `command_id`; state changes (start,
//   stop, pause, resume, retry / skip verification) also carry the
//   status the moderator saw as `expected_status`, so the server rejects
//   them as `stale_command` if the debate moved on. Messages, topic and
//   budget changes are valid in several statuses and carry none.
// - A command is pending until its ack (see the reducer); nothing claims
//   success before `command.accepted`.
// - No command is ever queued: one typed while disconnected may be stale
//   by the time the socket is back, so it is reported as not sent and the
//   moderator decides again with fresh state. On reconnect the snapshot
//   drops the pending commands (their acks were lost).

import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import type { Challenge } from '../api/types.ts'
import { debateReducer, initialDebateState } from './debateReducer.ts'
import { COMMAND_LABELS } from './labels.ts'
import {
  type ClientCommand,
  type CommandRequest,
  type ModeratorMessagePayload,
  NOT_FOUND_CLOSE_CODE,
  type ServerEvent,
  newCommandId,
  parseServerEvent,
} from './protocol.ts'

// `connecting`: first socket, or a manual retry, waiting for its snapshot.
// `open`: snapshot received, live events flowing.
// `reconnecting`: the socket dropped; a reconnect is scheduled or running.
// `lost`: gave up after `MAX_RECONNECT_ATTEMPTS`; `retry` starts again.
// `closed`: closed on purpose (unknown or terminal debate); no retry.
export type ConnectionState =
  | 'connecting'
  | 'open'
  | 'reconnecting'
  | 'lost'
  | 'closed'

export const RECONNECT_BASE_DELAY_MS = 500
export const RECONNECT_MAX_DELAY_MS = 10_000
export const MAX_RECONNECT_ATTEMPTS = 8

export const STOP_NOT_SENT_CODE = 'stop_not_sent'
const STOP_NOT_SENT_MESSAGE =
  'No se pudo enviar la orden de detener: no hay conexión con el servidor. ' +
  'Vuelve a pulsar «Detener debate» cuando se recupere la conexión.'

export const DECISION_NOT_SENT_CODE = 'decision_not_sent'
const DECISION_NOT_SENT_MESSAGE =
  'No se pudo enviar la decisión sobre la verificación: no hay conexión ' +
  'con el servidor. Vuelve a intentarlo cuando se recupere la conexión.'

export const COMMAND_NOT_SENT_CODE = 'command_not_sent'
function commandNotSentMessage(request: CommandRequest): string {
  return (
    `No se pudo enviar «${COMMAND_LABELS[request.type]}»: no hay conexión ` +
    'con el servidor. Vuelve a intentarlo cuando se recupere la conexión.'
  )
}

function notSentError(request: CommandRequest) {
  if (request.type === 'stop') {
    return { code: STOP_NOT_SENT_CODE, message: STOP_NOT_SENT_MESSAGE }
  }
  if (
    request.type === 'retry_verification' ||
    request.type === 'skip_verification'
  ) {
    return { code: DECISION_NOT_SENT_CODE, message: DECISION_NOT_SENT_MESSAGE }
  }
  return { code: COMMAND_NOT_SENT_CODE, message: commandNotSentMessage(request) }
}

// Commands conditional on the status the moderator saw.
const STATE_CHANGES: ReadonlySet<CommandRequest['type']> = new Set([
  'start',
  'stop',
  'pause',
  'resume',
  'end_round',
  'retry_verification',
  'skip_verification',
])

// Statuses after which the server has nothing more to send.
const TERMINAL_STATUSES: ReadonlySet<string> = new Set([
  'finished',
  'stopped',
  'failed',
])

// Delay before reconnect attempt `attempt` (1-based).
export function reconnectDelay(attempt: number): number {
  return Math.min(
    RECONNECT_BASE_DELAY_MS * 2 ** (attempt - 1),
    RECONNECT_MAX_DELAY_MS,
  )
}

export function debateSocketUrl(debateId: string): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const id = encodeURIComponent(debateId)
  return `${scheme}://${window.location.host}/ws/debates/${id}`
}

function statusOf(event: ServerEvent): string | null {
  if (event.type === 'debate.snapshot') return event.payload.debate.status
  if (event.type === 'debate.status') return event.payload.status
  return null
}

function detach(socket: WebSocket) {
  socket.onopen = null
  socket.onmessage = null
  socket.onclose = null
  socket.onerror = null
}

export function useDebateSocket(debateId: string) {
  const [state, dispatch] = useReducer(debateReducer, initialDebateState)
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const [reconnectAttempt, setReconnectAttempt] = useState(0)
  const socketRef = useRef<WebSocket | null>(null)
  const retryRef = useRef<() => void>(() => {})

  useEffect(() => {
    let socket: WebSocket | null = null
    let timer: ReturnType<typeof setTimeout> | null = null
    // Consecutive failed reconnects since the last snapshot.
    let attempts = 0
    // Whether the latest known debate status is terminal.
    let terminal = false

    const scheduleReconnect = () => {
      if (attempts >= MAX_RECONNECT_ATTEMPTS) {
        setConnection('lost')
        return
      }
      attempts += 1
      setReconnectAttempt(attempts)
      setConnection('reconnecting')
      timer = setTimeout(connect, reconnectDelay(attempts))
    }

    const connect = () => {
      timer = null
      const current = new WebSocket(debateSocketUrl(debateId))
      socket = current
      socketRef.current = current

      // `error` is followed by `close`; handle whichever comes first once.
      const ended = (code: number | null) => {
        if (socket !== current) return
        detach(current)
        socket = null
        socketRef.current = null
        if (code === NOT_FOUND_CLOSE_CODE || terminal) {
          setConnection('closed')
          return
        }
        scheduleReconnect()
      }

      current.onmessage = (message: MessageEvent) => {
        if (socket !== current) return
        const event = parseServerEvent(String(message.data))
        if (event === null) return
        const status = statusOf(event)
        if (status !== null) terminal = TERMINAL_STATUSES.has(status)
        dispatch({ type: 'event', event })
        if (event.type === 'debate.snapshot') {
          attempts = 0
          setReconnectAttempt(0)
          setConnection('open')
        }
      }
      current.onclose = (event: CloseEvent) => ended(event.code)
      current.onerror = () => {
        if (socket !== current) return
        current.close()
        ended(null)
      }
    }

    retryRef.current = () => {
      // Only after giving up: never while a socket or a retry is pending.
      if (socket !== null || timer !== null) return
      attempts = 0
      setReconnectAttempt(0)
      setConnection('connecting')
      connect()
    }

    connect()
    return () => {
      retryRef.current = () => {}
      if (timer !== null) clearTimeout(timer)
      if (socket !== null) {
        detach(socket)
        socket.close()
      }
      socket = null
      socketRef.current = null
    }
  }, [debateId])

  // The latest status, read when a command is sent.
  const status = state.debate?.status
  const statusRef = useRef(status)
  useEffect(() => {
    statusRef.current = status
  }, [status])

  // The command id when it was written to an open socket, else `null`
  // (reported as not sent, never queued).
  const send = useCallback((request: CommandRequest): string | null => {
    const socket = socketRef.current
    if (socket === null || socket.readyState !== WebSocket.OPEN) {
      dispatch({ type: 'error', ...notSentError(request) })
      return null
    }
    const commandId = newCommandId()
    const status = statusRef.current
    const command: ClientCommand = {
      ...request,
      command_id: commandId,
      ...(STATE_CHANGES.has(request.type) && status !== undefined
        ? { expected_status: status }
        : {}),
    }
    socket.send(JSON.stringify(command))
    dispatch({ type: 'commandSent', commandId, command: request.type })
    return commandId
  }, [])

  // True when written to the socket. Not reported when it could not be
  // sent: the container sends it again on the next snapshot.
  const start = useCallback((): boolean => {
    const socket = socketRef.current
    if (socket === null || socket.readyState !== WebSocket.OPEN) {
      return false
    }
    return send({ type: 'start' }) !== null
  }, [send])
  const stop = useCallback(() => send({ type: 'stop' }), [send])
  const pause = useCallback(() => send({ type: 'pause' }), [send])
  const resume = useCallback(() => send({ type: 'resume' }), [send])
  const endRound = useCallback(() => send({ type: 'end_round' }), [send])
  const retryVerification = useCallback(
    () => send({ type: 'retry_verification' }),
    [send],
  )
  const skipVerification = useCallback(
    () => send({ type: 'skip_verification' }),
    [send],
  )
  const sendModeratorMessage = useCallback(
    (payload: ModeratorMessagePayload) =>
      send({ type: 'moderator_message', payload }),
    [send],
  )
  const changeTopic = useCallback(
    (topic: string) => send({ type: 'change_topic', payload: { topic } }),
    [send],
  )
  const setBudget = useCallback(
    (maxCostEur: number) =>
      send({ type: 'set_budget', payload: { max_cost_eur: maxCostEur } }),
    [send],
  )
  const retry = useCallback(() => retryRef.current(), [])
  const dismissError = useCallback(() => dispatch({ type: 'dismissError' }), [])
  // Challenges fetched over REST (they are not in the snapshot).
  const loadChallenges = useCallback(
    (challenges: Challenge[]) =>
      dispatch({ type: 'challengesLoaded', debateId, challenges }),
    [debateId],
  )

  return {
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
  }
}
