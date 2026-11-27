// Typed REST client for the FastAPI backend (proxied under `/api`).

import type {
  Challenge,
  ChunkOut,
  Debate,
  DebateCreateInput,
  DebateAnalytics,
  DebateDefaults,
  DebateDiagnostics,
  DebateHistoryPage,
  DebateHistoryQuery,
  DocumentIngestOut,
  DocumentMetadataPatch,
  DocumentOut,
  ExportFile,
  ExportFormat,
  ExternalSourceOut,
  GlobalAnalytics,
  ModelProfile,
  Party,
  SettingValue,
  SettingsPayload,
  UploadOptions,
} from './types.ts'

// A failed request with Spanish messages ready to show to the user.
export class ApiError extends Error {
  readonly status: number
  readonly messages: string[]
  // Id of the existing document a 409 duplicate upload collides with.
  readonly duplicateOf: string | null
  // Validation message per body field (`loc: ['body', field]`); nested
  // fields are dotted, e.g. `config.model`.
  readonly fieldErrors: Record<string, string>

  constructor(
    status: number,
    messages: string[],
    duplicateOf: string | null = null,
    fieldErrors: Record<string, string> = {},
  ) {
    super(messages.join(' '))
    this.name = 'ApiError'
    this.status = status
    this.messages = messages
    this.duplicateOf = duplicateOf
    this.fieldErrors = fieldErrors
  }
}

async function send(url: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init)
  } catch {
    throw new ApiError(0, ['No se pudo conectar con el servidor.'])
  }
}

function failure(response: Response, body: unknown): ApiError {
  return new ApiError(
    response.status,
    errorMessages(response.status, body),
    duplicateOf(body),
    fieldErrors(body),
  )
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await send(url, init)
  const body: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    throw failure(response, body)
  }
  return body as T
}

function detailOf(body: unknown): unknown {
  return (body as { detail?: unknown } | null)?.detail
}

// FastAPI returns `detail` as a string, as a list of `{loc, msg}` or, for
// a duplicate upload, as one `{msg, type, duplicate_of}` object.
function errorMessages(status: number, body: unknown): string[] {
  const detail = detailOf(body)
  if (typeof detail === 'string') {
    return [detail]
  }
  if (typeof detail === 'object' && detail !== null && !Array.isArray(detail)) {
    const { msg } = detail as { msg?: unknown }
    if (typeof msg === 'string') {
      return [msg]
    }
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

function duplicateOf(body: unknown): string | null {
  const detail = detailOf(body)
  if (typeof detail !== 'object' || detail === null) {
    return null
  }
  const { duplicate_of: id } = detail as { duplicate_of?: unknown }
  return typeof id === 'string' ? id : null
}

// First message per field of a FastAPI validation error; a nested
// field is keyed by its dotted path (`['body', 'config', 'model']` →
// `config.model`).
function fieldErrors(body: unknown): Record<string, string> {
  const detail = detailOf(body)
  const fields: Record<string, string> = {}
  if (!Array.isArray(detail)) {
    return fields
  }
  for (const item of detail) {
    const { loc, msg } = item as { loc?: unknown; msg?: unknown }
    if (
      !Array.isArray(loc) ||
      loc.length < 2 ||
      loc[0] !== 'body' ||
      !loc.every((part) => typeof part === 'string') ||
      typeof msg !== 'string'
    ) {
      continue
    }
    const field = loc.slice(1).join('.')
    if (!(field in fields)) {
      fields[field] = msg
    }
  }
  return fields
}

export function listParties(): Promise<Party[]> {
  return request<Party[]>('/api/parties')
}

export function getDebateDefaults(): Promise<DebateDefaults> {
  return request<DebateDefaults>('/api/debates/defaults')
}

export function fetchModels(): Promise<ModelProfile[]> {
  return request<ModelProfile[]>('/api/models')
}

export function createDebate(input: DebateCreateInput): Promise<Debate> {
  return request<Debate>('/api/debates', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  })
}

export function listDocuments(): Promise<DocumentOut[]> {
  return request<DocumentOut[]>('/api/documents')
}

// The browser sets the multipart boundary, so no content type is given.
export function uploadDocument(
  file: File,
  { partyId, sourceType, metadata = {} }: UploadOptions = {},
): Promise<DocumentIngestOut> {
  const body = new FormData()
  body.append('file', file)
  if (partyId) body.append('party_id', partyId)
  if (sourceType) body.append('source_type', sourceType)
  for (const [field, value] of Object.entries(metadata)) {
    const trimmed = value?.trim() ?? ''
    if (trimmed !== '') body.append(field, trimmed)
  }
  return request<DocumentIngestOut>('/api/documents', { method: 'POST', body })
}

export function updateDocumentMetadata(
  id: string,
  patch: DocumentMetadataPatch,
): Promise<DocumentOut> {
  return request<DocumentOut>(
    `/api/documents/${encodeURIComponent(id)}/metadata`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    },
  )
}

export function reindexDocument(
  id: string,
  force = false,
): Promise<DocumentIngestOut> {
  return request<DocumentIngestOut>(
    `/api/documents/${encodeURIComponent(id)}/reindex?force=${force}`,
    { method: 'POST' },
  )
}

export async function deleteDocument(id: string): Promise<void> {
  await request<null>(`/api/documents/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  })
}

export function getChunk(documentId: string, chunkId: string): Promise<ChunkOut> {
  return request<ChunkOut>(
    `/api/documents/${encodeURIComponent(documentId)}/chunks/` +
      encodeURIComponent(chunkId),
  )
}

// External web sources stored with a debate (never in the local index).
export function listExternalSources(
  debateId: string,
): Promise<ExternalSourceOut[]> {
  return request(
    `/api/debates/${encodeURIComponent(debateId)}/external-sources`,
  )
}

// Adds one external source to the local corpus. It sends the explicit
// confirmation: call it only after the user confirmed.
export function promoteExternalSource(
  debateId: string,
  sourceId: string,
  partyId: string | null = null,
): Promise<DocumentIngestOut> {
  const body: { confirm: true; party_id?: string } = { confirm: true }
  if (partyId) body.party_id = partyId
  return request<DocumentIngestOut>(
    `/api/debates/${encodeURIComponent(debateId)}/external-sources/` +
      `${encodeURIComponent(sourceId)}/promote`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    },
  )
}

// Direct challenges of a debate, oldest first.
export function listChallenges(debateId: string): Promise<Challenge[]> {
  return request(`/api/debates/${encodeURIComponent(debateId)}/challenges`)
}

// Moderator diagnostics: usage, caches, coordinator decisions, warnings.
export function getDiagnostics(debateId: string): Promise<DebateDiagnostics> {
  return request(`/api/debates/${encodeURIComponent(debateId)}/diagnostics`)
}

// `?q=…&party_id=…&status=…`, without blank filters; `''` when empty.
export function historyQueryString(query: DebateHistoryQuery): string {
  const params = new URLSearchParams()
  const q = query.q?.trim() ?? ''
  if (q !== '') params.append('q', q)
  for (const id of query.partyIds ?? []) params.append('party_id', id)
  for (const status of query.statuses ?? []) params.append('status', status)
  if (query.createdFrom) params.append('created_from', query.createdFrom)
  if (query.createdTo) params.append('created_to', query.createdTo)
  if (query.sort) params.append('sort', query.sort)
  if (query.order) params.append('order', query.order)
  if (query.limit !== undefined) params.append('limit', String(query.limit))
  if (query.offset !== undefined) params.append('offset', String(query.offset))
  const text = params.toString()
  return text === '' ? '' : `?${text}`
}

// The debate history, read-only: it never starts or resumes a debate.
export function listDebates(
  query: DebateHistoryQuery = {},
): Promise<DebateHistoryPage> {
  return request<DebateHistoryPage>(`/api/debates${historyQueryString(query)}`)
}

export function renameDebate(id: string, title: string): Promise<Debate> {
  return request<Debate>(`/api/debates/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  })
}

// Sends the explicit confirmation: call it only after the user confirmed.
export async function deleteDebate(id: string): Promise<void> {
  await request<null>(`/api/debates/${encodeURIComponent(id)}?confirm=true`, {
    method: 'DELETE',
  })
}

// A new `created` debate with the same question, parties and settings.
export function duplicateDebate(id: string): Promise<Debate> {
  return request<Debate>(
    `/api/debates/${encodeURIComponent(id)}/duplicate`,
    { method: 'POST' },
  )
}

const EXPORT_EXTENSIONS: Record<ExportFormat, string> = {
  markdown: 'md',
  json: 'json',
}

// `attachment; filename="x.md"` → `x.md`.
function attachmentName(header: string | null): string | null {
  const match = /filename="?([^";]+)"?/i.exec(header ?? '')
  return match === null ? null : match[1].trim() || null
}

// A file download named as the server suggests (`fallback` otherwise).
async function download(url: string, fallback: string): Promise<ExportFile> {
  const response = await send(url)
  if (!response.ok) {
    throw failure(response, await response.json().catch(() => null))
  }
  return {
    blob: await response.blob(),
    filename:
      attachmentName(response.headers.get('Content-Disposition')) ?? fallback,
  }
}

// An ended debate as a Markdown or JSON file (409 while it can resume).
export function exportDebate(
  id: string,
  format: ExportFormat,
): Promise<ExportFile> {
  return download(
    `/api/debates/${encodeURIComponent(id)}/export?format=${format}`,
    `debate-${id}.${EXPORT_EXTENSIONS[format]}`,
  )
}

// A debate's operational diagnostics as a JSON file (any status).
export function exportDiagnostics(id: string): Promise<ExportFile> {
  return download(
    `/api/debates/${encodeURIComponent(id)}/diagnostics/export`,
    `debate-${id}-diagnostics.json`,
  )
}

// Usage and costs over every debate, from persisted records.
export function getAnalytics(): Promise<GlobalAnalytics> {
  return request<GlobalAnalytics>('/api/analytics')
}

export function getDebateAnalytics(id: string): Promise<DebateAnalytics> {
  return request<DebateAnalytics>(
    `/api/debates/${encodeURIComponent(id)}/analytics`,
  )
}

// Application settings and new-debate defaults (never secrets).
export function getSettings(): Promise<SettingsPayload> {
  return request<SettingsPayload>('/api/settings')
}

// Stores overrides, all or none: a 422 names each refused key.
export function updateSettings(
  values: Record<string, SettingValue>,
): Promise<SettingsPayload> {
  return request<SettingsPayload>('/api/settings', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(values),
  })
}

// Drops the stored override of `key` (409 when set by the environment).
export function resetSetting(key: string): Promise<SettingsPayload> {
  return request<SettingsPayload>(`/api/settings/${encodeURIComponent(key)}`, {
    method: 'DELETE',
  })
}
