// Spanish labels for codes sent by the backend.

import type {
  DebateStatus,
  DocumentFormat,
  DocumentStatus,
  EvidenceStatus,
  GroundingMode,
  IngestAction,
  InterventionKind,
  SourceType,
} from '../api/types.ts'

export const STATUS_LABELS: Record<DebateStatus, string> = {
  created: 'Preparado',
  running: 'En curso',
  paused: 'En pausa',
  stopped: 'Detenido',
  finished: 'Finalizado',
  failed: 'Con errores',
  interrupted: 'Interrumpido',
}

export const KIND_LABELS: Record<InterventionKind, string> = {
  opening: 'Apertura',
  reply: 'Réplica',
  moderator: 'Moderación',
}

// Used when the status came from a snapshot, which carries only the code.
const REASON_LABELS: Record<string, string> = {
  moderator_stop: 'El moderador ha detenido el debate.',
  server_shutdown: 'El servidor se ha detenido y el debate se interrumpió.',
  budget_exhausted: 'Debate en pausa: se ha alcanzado el presupuesto máximo.',
  pricing_unavailable:
    'Debate en pausa: no se conoce el precio del modelo de lenguaje.',
  llm_timeout: 'El modelo de lenguaje no respondió a tiempo.',
  llm_authentication: 'El proveedor del modelo de lenguaje rechazó las credenciales.',
  llm_rate_limit: 'El proveedor del modelo de lenguaje limitó las peticiones.',
  internal_error: 'Se produjo un error interno y el debate se detuvo.',
}

// Startup recovery records `server_crash`, optionally with a `:detail`
// suffix (e.g. `server_crash:checkpoint_mismatch`).
const CRASH_REASON_PREFIX = 'server_crash'
const CRASH_LABEL =
  'El debate se interrumpió por un cierre inesperado del servidor.'

// Shown when an ended debate carries neither message nor reason, so the
// outcome is never left unexplained.
export const STATUS_EXPLANATIONS: Partial<Record<DebateStatus, string>> = {
  paused: 'Debate en pausa.',
  stopped: 'El debate se ha detenido.',
  failed: 'El debate terminó con errores.',
  interrupted: CRASH_LABEL,
}

export function reasonLabel(reason: string | null): string | null {
  if (reason === null) {
    return null
  }
  if (reason.startsWith(CRASH_REASON_PREFIX)) {
    return CRASH_LABEL
  }
  return REASON_LABELS[reason] ?? `Motivo: ${reason}`
}

export const DOCUMENT_STATUS_LABELS: Record<DocumentStatus, string> = {
  pending: 'Pendiente',
  indexed: 'Indexado',
  failed: 'Error',
  stale: 'Desactualizado — requiere reindexar',
}

export const SOURCE_TYPE_LABELS: Record<SourceType, string> = {
  party_program: 'Programa del partido',
  reference: 'Documento de referencia',
}

export const FORMAT_LABELS: Record<DocumentFormat, string> = {
  pdf: 'PDF',
  txt: 'Texto',
  markdown: 'Markdown',
  docx: 'Word',
}

export const INGEST_ACTION_LABELS: Record<IngestAction, string> = {
  created: 'Documento indexado',
  updated: 'Documento actualizado',
  unchanged: 'Sin cambios: el documento ya estaba indexado',
  failed: 'No se pudo indexar el documento',
}

export const GROUNDING_MODE_LABELS: Record<GroundingMode, string> = {
  simulation: 'Simulación',
  documentary: 'Documental',
}

export const EVIDENCE_STATUS_LABELS: Record<EvidenceStatus, string> = {
  supported: 'Con respaldo documental',
  unsupported: 'Sin respaldo documental',
  no_evidence: 'Sin evidencia disponible',
}
