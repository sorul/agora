// Typed REST client for the FastAPI backend (proxied under `/api`).

import type {
  Debate,
  DebateConfig,
  DebateCreateInput,
  Party,
} from './types.ts'

// A failed request with Spanish messages ready to show to the user.
export class ApiError extends Error {
  readonly status: number
  readonly messages: string[]

  constructor(status: number, messages: string[]) {
    super(messages.join(' '))
    this.name = 'ApiError'
    this.status = status
    this.messages = messages
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, init)
  } catch {
    throw new ApiError(0, ['No se pudo conectar con el servidor.'])
  }
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    throw new ApiError(response.status, errorMessages(response.status, body))
  }
  return body as T
}

// FastAPI returns `detail` as a string or as a list of `{loc, msg}`.
function errorMessages(status: number, body: unknown): string[] {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') {
    return [detail]
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown }).msg)
      .filter((msg): msg is string => typeof msg === 'string')
    if (messages.length > 0) {
      return messages
    }
  }
  return [`Error inesperado del servidor (${status}).`]
}

export function listParties(): Promise<Party[]> {
  return request<Party[]>('/api/parties')
}

export function getDebateDefaults(): Promise<DebateConfig> {
  return request<DebateConfig>('/api/debates/defaults')
}

export function createDebate(input: DebateCreateInput): Promise<Debate> {
  return request<Debate>('/api/debates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  })
}
