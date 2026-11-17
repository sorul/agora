// In-memory stand-in for the browser `WebSocket`, driven by the test.

import { act } from '@testing-library/react'
import type { ServerEvent } from '../debate/protocol.ts'

export class FakeWebSocket {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  static instances: FakeWebSocket[] = []

  readonly url: string
  readyState = FakeWebSocket.CONNECTING
  sent: unknown[] = []
  closedByClient = false
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: ((event: { code: number }) => void) | null = null
  onerror: (() => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeWebSocket.instances.push(this)
  }

  static latest(): FakeWebSocket {
    const socket = FakeWebSocket.instances.at(-1)
    if (socket === undefined) {
      throw new Error('No WebSocket was created')
    }
    return socket
  }

  // Sockets neither closed by the client nor by the server.
  static live(): FakeWebSocket[] {
    return FakeWebSocket.instances.filter(
      (s) => s.readyState !== FakeWebSocket.CLOSED,
    )
  }

  get hasListeners(): boolean {
    return (
      this.onopen !== null ||
      this.onmessage !== null ||
      this.onclose !== null ||
      this.onerror !== null
    )
  }

  send(data: string) {
    if (this.readyState !== FakeWebSocket.OPEN) {
      throw new Error('send() on a socket that is not open')
    }
    this.sent.push(JSON.parse(data))
  }

  // A real socket fires `close` later; the hook detaches its listeners
  // before closing, so nothing is fired here.
  close() {
    this.closedByClient = true
    this.readyState = FakeWebSocket.CLOSED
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
      this.readyState = FakeWebSocket.CLOSED
      this.onclose?.({ code })
    })
  }

  // Browsers fire `error` and then `close`.
  fail(code = 1006) {
    act(() => {
      this.onerror?.()
      this.readyState = FakeWebSocket.CLOSED
      this.onclose?.({ code })
    })
  }
}
