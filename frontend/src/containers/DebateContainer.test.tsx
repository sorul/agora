import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ServerEvent } from '../debate/protocol.ts'
import {
  DEBATE_ID,
  completed,
  detail,
  intervention,
  snapshot,
  started,
  token,
} from '../test/fixtures.ts'
import { DebateContainer } from './DebateContainer.tsx'

class FakeWebSocket {
  static readonly OPEN = 1
  static instances: FakeWebSocket[] = []

  readonly url: string
  readyState = 0
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  onerror: (() => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeWebSocket.instances.push(this)
  }

  send(data: string) {
    this.sent.push(JSON.parse(data))
  }

  close() {
    this.readyState = 3
  }

  open() {
    act(() => {
      this.readyState = FakeWebSocket.OPEN
      this.onopen?.()
    })
  }

  receive(event: ServerEvent) {
    act(() => this.onmessage?.({ data: JSON.stringify(event) }))
  }

  serverClose(code: number) {
    act(() => {
      this.readyState = 3
      this.onclose?.({ code })
    })
  }
}

function latestSocket() {
  return FakeWebSocket.instances.at(-1)!
}

beforeEach(() => {
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function running(seq: number) {
  return snapshot(seq, {
    debate: { ...detail().debate, status: 'running' },
  })
}

describe('DebateContainer', () => {
  it('connects to the debate socket and starts a new debate once', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()

    expect(socket.url).toMatch(/\/ws\/debates\/debate-1$/)

    socket.receive(snapshot(0))
    socket.receive(snapshot(0))

    expect(socket.sent).toEqual([{ type: 'start' }])
  })

  it('does not start a debate that is already running', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(3))

    expect(socket.sent).toEqual([])
  })

  it('sends stop when the moderator presses the stop button', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))

    fireEvent.click(screen.getByRole('button', { name: 'Detener debate' }))

    expect(socket.sent).toEqual([{ type: 'stop' }])
  })

  it('streams live text and then shows the stored intervention', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive(running(0))
    socket.receive(started(1, 'i-1'))
    socket.receive(token(2, 'i-1', 'Buenos días'))

    expect(screen.getByText('Buenos días')).toBeDefined()
    expect(screen.getByText('Hablando…')).toBeDefined()

    socket.receive(completed(3, intervention('i-1', 'Buenos días, @PBE.', {
      addressed_to: ['p-beta'],
    })))

    expect(screen.getByText('Buenos días, @PBE.')).toBeDefined()
    expect(screen.queryByText('Hablando…')).toBeNull()
    expect(screen.getByText('Se dirige a: PBE')).toBeDefined()
  })

  it('reconnects once for a fresh snapshot after a slow-client close', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const first = latestSocket()
    first.open()
    first.receive(running(0))
    first.serverClose(1013)

    expect(FakeWebSocket.instances).toHaveLength(2)

    const second = latestSocket()
    second.open()
    second.serverClose(1013)

    expect(FakeWebSocket.instances).toHaveLength(2)
    expect(screen.getByRole('alert').textContent).toMatch(/conexión/i)
  })

  it('shows server errors to the moderator', () => {
    render(<DebateContainer debateId={DEBATE_ID} />)
    const socket = latestSocket()
    socket.open()
    socket.receive({
      type: 'error',
      debate_id: DEBATE_ID,
      intervention_id: null,
      seq: null,
      payload: { code: 'debate_not_found', message: 'El debate no existe.' },
    })
    socket.serverClose(4404)

    expect(screen.getByRole('alert').textContent).toBe('El debate no existe.')
  })
})
