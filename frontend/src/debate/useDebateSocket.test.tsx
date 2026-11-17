import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FakeWebSocket } from '../test/fakeWebSocket.ts'
import {
  DEBATE_ID,
  completed,
  detail,
  intervention,
  snapshot,
  started,
  startedPayload,
  token,
} from '../test/fixtures.ts'
import type { DebateStatus } from '../api/types.ts'
import {
  MAX_RECONNECT_ATTEMPTS,
  STOP_NOT_SENT_CODE,
  reconnectDelay,
  useDebateSocket,
} from './useDebateSocket.ts'

beforeEach(() => {
  vi.useFakeTimers()
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

function withStatus(seq: number, status: DebateStatus, overrides = {}) {
  return snapshot(seq, {
    debate: { ...detail().debate, status },
    ...overrides,
  })
}

function advance(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms)
  })
}

function connected(status: DebateStatus = 'running', seq = 0) {
  const hook = renderHook(() => useDebateSocket(DEBATE_ID))
  const socket = FakeWebSocket.latest()
  socket.open()
  socket.receive(withStatus(seq, status))
  return { hook, socket }
}

describe('reconnectDelay', () => {
  it('doubles from 500 ms up to a 10 s cap', () => {
    const delays = Array.from({ length: MAX_RECONNECT_ATTEMPTS }, (_, i) =>
      reconnectDelay(i + 1),
    )

    expect(delays).toEqual([500, 1000, 2000, 4000, 8000, 10000, 10000, 10000])
  })
})

describe('useDebateSocket reconnection', () => {
  it('is open only once the snapshot arrived', () => {
    const { result } = renderHook(() => useDebateSocket(DEBATE_ID))
    const socket = FakeWebSocket.latest()
    socket.open()

    expect(result.current.connection).toBe('connecting')

    socket.receive(withStatus(0, 'running'))

    expect(result.current.connection).toBe('open')
  })

  it('reconnects after an unexpected close following the backoff', () => {
    const { hook, socket } = connected()
    socket.serverClose(1006)

    expect(hook.result.current.connection).toBe('reconnecting')
    expect(hook.result.current.reconnectAttempt).toBe(1)
    advance(499)
    expect(FakeWebSocket.instances).toHaveLength(1)
    advance(1)
    expect(FakeWebSocket.instances).toHaveLength(2)
  })

  it('reconnects after an error, scheduling a single attempt', () => {
    const { socket } = connected()
    socket.fail()
    advance(500)

    expect(FakeWebSocket.instances).toHaveLength(2)
    advance(60_000)
    expect(FakeWebSocket.instances).toHaveLength(2)
  })

  it('backs off, then gives up and exposes a lost connection', () => {
    const { hook, socket } = connected()
    socket.serverClose(1013)

    for (let attempt = 1; attempt <= MAX_RECONNECT_ATTEMPTS; attempt++) {
      advance(reconnectDelay(attempt) - 1)
      expect(FakeWebSocket.instances).toHaveLength(attempt)
      advance(1)
      expect(FakeWebSocket.instances).toHaveLength(attempt + 1)
      FakeWebSocket.latest().fail()
    }

    expect(hook.result.current.connection).toBe('lost')
    advance(10 * 60_000)
    expect(FakeWebSocket.instances).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1)
  })

  it('retries on demand after giving up, with a fresh backoff', () => {
    const { hook, socket } = connected()
    socket.serverClose(1006)
    for (let attempt = 1; attempt <= MAX_RECONNECT_ATTEMPTS; attempt++) {
      advance(reconnectDelay(attempt))
      FakeWebSocket.latest().fail()
    }
    const before = FakeWebSocket.instances.length

    act(() => hook.result.current.retry())

    expect(FakeWebSocket.instances).toHaveLength(before + 1)
    expect(hook.result.current.connection).toBe('connecting')
    FakeWebSocket.latest().fail()
    advance(500)
    expect(FakeWebSocket.instances).toHaveLength(before + 2)
  })

  it('ignores a manual retry while a reconnect is pending', () => {
    const { hook, socket } = connected()
    socket.serverClose(1006)

    act(() => hook.result.current.retry())

    expect(FakeWebSocket.instances).toHaveLength(1)
  })

  it('resets the backoff after a successful snapshot', () => {
    const { socket } = connected()
    socket.serverClose(1006)
    advance(500)
    FakeWebSocket.latest().fail()
    advance(1000)
    const third = FakeWebSocket.latest()
    third.open()
    third.receive(withStatus(4, 'running'))
    third.serverClose(1006)
    advance(500)

    expect(FakeWebSocket.instances).toHaveLength(4)
  })

  it('keeps exactly one live socket and detaches stale ones', () => {
    const { socket } = connected()
    socket.serverClose(1006)
    advance(500)
    FakeWebSocket.latest().fail()
    advance(1000)

    expect(FakeWebSocket.live()).toEqual([FakeWebSocket.latest()])
    for (const stale of FakeWebSocket.instances.slice(0, -1)) {
      expect(stale.hasListeners).toBe(false)
    }
  })

  it('ignores events from a stale socket', () => {
    const { hook, socket } = connected('running', 3)
    const staleMessage = socket.onmessage!
    socket.serverClose(1006)
    advance(500)
    const second = FakeWebSocket.latest()
    second.open()
    second.receive(withStatus(10, 'running'))

    act(() => staleMessage({ data: JSON.stringify(started(11, 'i-stale')) }))

    expect(hook.result.current.state.live).toEqual({})
    expect(hook.result.current.state.cursor).toBe(10)
  })

  it('closes the socket and cancels pending retries on unmount', () => {
    const { hook, socket } = connected()
    socket.serverClose(1006)
    hook.unmount()
    advance(60_000)

    expect(FakeWebSocket.instances).toHaveLength(1)

    const other = renderHook(() => useDebateSocket('debate-2'))
    const live = FakeWebSocket.latest()
    other.unmount()

    expect(live.closedByClient).toBe(true)
    expect(live.hasListeners).toBe(false)
  })

  it('does not retry after the server says the debate does not exist', () => {
    const { result } = renderHook(() => useDebateSocket(DEBATE_ID))
    const socket = FakeWebSocket.latest()
    socket.open()
    socket.serverClose(4404)
    advance(60_000)

    expect(FakeWebSocket.instances).toHaveLength(1)
    expect(result.current.connection).toBe('closed')
  })

  it.each<DebateStatus>(['finished', 'stopped', 'failed', 'interrupted'])(
    'does not retry once the debate is %s',
    (status) => {
      const { hook, socket } = connected(status)
      socket.serverClose(1000)
      advance(60_000)

      expect(FakeWebSocket.instances).toHaveLength(1)
      expect(hook.result.current.connection).toBe('closed')
    },
  )

  it('does not retry after a live status event ends the debate', () => {
    const { hook, socket } = connected()
    socket.receive({
      type: 'debate.status',
      debate_id: DEBATE_ID,
      intervention_id: null,
      seq: 1,
      payload: { status: 'finished', reason: null, message: null },
    })
    socket.serverClose(1001)
    advance(60_000)

    expect(FakeWebSocket.instances).toHaveLength(1)
    expect(hook.result.current.connection).toBe('closed')
  })
})

describe('useDebateSocket state across reconnects', () => {
  it('does not duplicate interventions or streamed text', () => {
    const { hook, socket } = connected()
    const first = intervention('i-1', 'Hola a todos.')
    socket.receive(started(1, 'i-1'))
    socket.receive(token(2, 'i-1', 'Hola a todos.'))
    socket.receive(completed(3, first))
    socket.receive(started(4, 'i-2', 'p-beta'))
    socket.receive(token(5, 'i-2', 'Bue'))
    socket.serverClose(1006)
    advance(500)

    const second = FakeWebSocket.latest()
    second.open()
    second.receive(
      withStatus(5, 'running', {
        interventions: [first],
        live_intervention: { ...startedPayload('i-2', 'p-beta'), text: 'Bue' },
      }),
    )
    second.receive(token(5, 'i-2', 'Bue'))
    second.receive(completed(3, first))
    second.receive(token(6, 'i-2', 'nos días'))

    const { state } = hook.result.current
    expect(state.interventions.map((i) => i.id)).toEqual(['i-1'])
    expect(state.live['i-2']?.text).toBe('Buenos días')
    expect(state.cursor).toBe(6)
  })

  it('adopts the higher snapshot cursor after a backend restart', () => {
    const { hook, socket } = connected('running', 30)
    socket.receive(started(31, 'i-2'))
    socket.receive(token(38, 'i-2', 'A medias'))
    socket.serverClose(1012)
    advance(500)
    FakeWebSocket.latest().fail()
    advance(1000)

    const restarted = FakeWebSocket.latest()
    restarted.open()
    restarted.receive(
      withStatus(257, 'interrupted', {
        interventions: [intervention('i-1', 'Primera.')],
      }),
    )
    restarted.receive(token(39, 'i-2', 'tardío'))

    const { state } = hook.result.current
    expect(state.cursor).toBe(257)
    expect(state.debate?.status).toBe('interrupted')
    expect(state.live).toEqual({})
    expect(state.interventions.map((i) => i.id)).toEqual(['i-1'])

    restarted.serverClose(1000)
    advance(60_000)
    expect(hook.result.current.connection).toBe('closed')
  })

  it('sends stop on the current socket after reconnecting', () => {
    const { hook, socket } = connected()
    socket.serverClose(1006)
    advance(500)
    const second = FakeWebSocket.latest()
    second.open()
    second.receive(withStatus(4, 'running'))

    act(() => hook.result.current.stop())

    expect(socket.sent).toEqual([])
    expect(second.sent).toEqual([{ type: 'stop' }])
  })

  it('reports a stop that could not be sent while disconnected', () => {
    const { hook, socket } = connected()
    socket.serverClose(1006)

    act(() => hook.result.current.stop())

    expect(hook.result.current.state.error?.code).toBe(STOP_NOT_SENT_CODE)

    advance(500)
    const second = FakeWebSocket.latest()
    second.open()
    second.receive(withStatus(4, 'running'))

    expect(second.sent).toEqual([])
    expect(hook.result.current.state.error).toBeNull()
  })

  it('reports whether start was actually sent', () => {
    const { result } = renderHook(() => useDebateSocket(DEBATE_ID))
    let sent = true
    act(() => {
      sent = result.current.start()
    })
    expect(sent).toBe(false)

    const socket = FakeWebSocket.latest()
    socket.open()
    act(() => {
      sent = result.current.start()
    })
    expect(sent).toBe(true)
    expect(socket.sent).toEqual([{ type: 'start' }])
  })
})
