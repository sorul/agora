// Connects to `/ws/debates/{id}` and feeds the debate reducer.

import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import { debateReducer, initialDebateState } from './debateReducer.ts'
import {
  type ClientCommand,
  SLOW_CLIENT_CLOSE_CODE,
  parseServerEvent,
} from './protocol.ts'

export type ConnectionState = 'connecting' | 'open' | 'closed'

export function debateSocketUrl(debateId: string): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const id = encodeURIComponent(debateId)
  return `${scheme}://${window.location.host}/ws/debates/${id}`
}

export function useDebateSocket(debateId: string) {
  const [state, dispatch] = useReducer(debateReducer, initialDebateState)
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const socketRef = useRef<WebSocket | null>(null)

  useEffect(() => {
    let active = true
    // A slow client is dropped with 1013; reconnecting yields a fresh
    // snapshot. Allow one reconnect per received snapshot so a socket that
    // never catches up does not loop.
    let mayReconnect = true

    const connect = () => {
      const socket = new WebSocket(debateSocketUrl(debateId))
      socketRef.current = socket
      setConnection('connecting')
      socket.onopen = () => {
        if (active) setConnection('open')
      }
      socket.onmessage = (message: MessageEvent) => {
        if (!active) return
        const event = parseServerEvent(String(message.data))
        if (event === null) return
        if (event.type === 'debate.snapshot') mayReconnect = true
        dispatch({ type: 'event', event })
      }
      socket.onclose = (event: CloseEvent) => {
        if (!active) return
        if (event.code === SLOW_CLIENT_CLOSE_CODE && mayReconnect) {
          mayReconnect = false
          connect()
          return
        }
        setConnection('closed')
      }
    }

    connect()
    return () => {
      active = false
      socketRef.current?.close()
      socketRef.current = null
    }
  }, [debateId])

  const send = useCallback((command: ClientCommand) => {
    const socket = socketRef.current
    if (socket !== null && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(command))
    }
  }, [])

  const start = useCallback(() => send({ type: 'start' }), [send])
  const stop = useCallback(() => send({ type: 'stop' }), [send])

  return { state, connection, start, stop }
}
