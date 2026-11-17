// Spanish labels for codes sent by the backend.

import type { DebateStatus, InterventionKind } from '../api/types.ts'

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
