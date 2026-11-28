// Spanish display labels of the reason and status codes the backend
// emits in diagnostics, trace payloads, analytics, command acks and
// `status_reason` (catalogue: `odd/tasks/phase-6-reason-codes.md`).
// Codes stay English everywhere else; an unknown code is shown as it is.

const CODE_LABELS: Record<string, string> = {
  // Debate status.
  created: 'Preparado',
  running: 'En curso',
  pausing: 'Pausando',
  paused: 'En pausa',
  awaiting_verification: 'Esperando decisión sobre la verificación',
  interrupted: 'Interrumpido',
  stopped: 'Detenido',
  finished: 'Finalizado',
  failed: 'Con errores',
  // Status reasons.
  moderator_pause: 'Pausa del moderador',
  auto_pause: 'Pausa automática tras la intervención',
  moderator_ended: 'Ronda cerrada por el moderador',
  moderator_message: 'Mensaje del moderador',
  moderator_stop: 'Detenido por el moderador',
  server_shutdown: 'Parada del servidor',
  server_crash: 'Cierre inesperado del servidor',
  checkpoint_mismatch: 'el estado guardado no coincide',
  verification_failed: 'Verificación fallida',
  budget_exhausted: 'Presupuesto agotado',
  pricing_unavailable: 'Precio del modelo desconocido',
  llm_timeout: 'El modelo de lenguaje no respondió a tiempo',
  llm_authentication: 'Credenciales rechazadas por el proveedor',
  llm_rate_limit: 'Límite de peticiones del proveedor',
  llm_provider_error: 'Error del proveedor del modelo de lenguaje',
  internal_error: 'Error interno',
  execution_failed: 'Fallo de ejecución',
  parallel_opening: 'Apertura en paralelo',
  // Moderator command codes and outcomes.
  debate_not_found: 'El debate no existe',
  invalid_message: 'Mensaje mal formado',
  invalid_payload: 'Datos de la orden no válidos',
  invalid_recipient: 'El destinatario no participa en el debate',
  invalid_reference: 'La intervención citada no es de este debate',
  already_running: 'El debate ya está en curso',
  not_startable: 'Solo se puede iniciar un debate recién creado',
  not_running: 'El debate no está en curso',
  not_resumable: 'Este debate no se puede reanudar',
  not_awaiting_verification: 'El debate no espera una decisión de verificación',
  budget_below_committed: 'El presupuesto es menor que el coste ya comprometido',
  stale_command: 'El estado del debate cambió antes de aplicar la orden',
  command_interrupted: 'El servidor se reinició antes de confirmar la orden',
  accepted: 'Aceptada',
  rejected: 'Rechazada',
  pending: 'Pendiente',
  // Coordinator decisions.
  moderator_priority: 'Prioridad del moderador',
  pending_reply: 'Réplica pendiente',
  reply_request: 'Petición de réplica',
  opening: 'Apertura',
  balance: 'Equilibrio de turnos',
  balance_llm: 'Desempate del coordinador',
  all_spoke: 'Todos los partidos han intervenido',
  no_eligible_speaker: 'Ningún partido puede intervenir',
  no_rule_matched: 'Ninguna regla de coordinación aplicable',
  answered_challenge: 'Reto respondido en esta ronda',
  open_contradiction: 'Contradicción pendiente',
  topic_changed: 'Cambio de tema',
  repetition: 'Repetición detectada',
  llm_skipped: 'Modelo de lenguaje omitido',
  disabled: 'desactivado',
  call_cap: 'límite de llamadas alcanzado',
  llm_failed: 'Fallo del modelo de lenguaje',
  llm_error: 'error del modelo',
  error: 'error',
  llm_rejected: 'Respuesta del modelo descartada',
  malformed: 'Respuesta ilegible',
  unknown_speaker: 'Partido desconocido',
  ineligible_speaker: 'Partido que no puede intervenir ahora',
  missing_reason: 'Sin motivo operativo',
  reason_too_long: 'Motivo demasiado largo',
  // Memory summaries.
  empty: 'Vacío',
  schema_invalid: 'Formato no válido',
  over_limit: 'Supera el tamaño máximo',
  valid: 'Válido',
  // Challenges.
  expired: 'Caducado',
  dropped: 'Descartado',
  answered: 'Respondido',
  invalid_target: 'Destinatario no válido',
  unknown: 'Partido desconocido',
  self: 'Un partido se interpeló a sí mismo',
  no_reply: 'Sin respuesta a tiempo',
  debate_finished: 'El debate terminó',
  repeated_answered: 'Repite un reto ya respondido',
  // Repetition kinds.
  exact: 'Repetición exacta',
  near_duplicate: 'Intervención casi idéntica',
  circular_exchange: 'Intercambio circular',
  repeated_challenge: 'Reto ya respondido',
  // Directed questions and rounds.
  cancelled: 'Cancelado',
  unanswerable: 'Sin respuesta posible',
  debate_stopped: 'El debate se detuvo',
  debate_failed: 'El debate falló',
  no_turns_left: 'No quedaban turnos',
  completed: 'Completado',
  not_applicable: 'No aplica: verificación desactivada',
  skipped: 'Continuado sin verificación',
  // Verification and retrieval errors.
  timeout: 'tiempo agotado',
  budget: 'Presupuesto insuficiente',
  external_source_disabled: 'Fuentes externas desactivadas',
  not_configured: 'Recuperación no configurada',
  // Claim verdicts.
  supported: 'Respaldada',
  contradicted: 'Contradicha',
  insufficient_evidence: 'Evidencia insuficiente',
  not_verifiable: 'No verificable',
  // Ledger accounting.
  actual: 'Uso informado por el proveedor',
  estimated: 'Estimación de Ágora',
  incomplete: 'Llamada incompleta',
  // Analytics.
  provider_billed_cost: 'Coste facturado por el proveedor',
  failed_vs_cancelled_split: 'Separación entre llamadas fallidas y canceladas',
  // Trace kinds.
  speaker_selected: 'Decisión del coordinador',
  moderator_command: 'Orden del moderador',
  challenge: 'Reto',
  retrieval: 'Recuperación de documentos',
  verification: 'Verificación',
  memory_updated: 'Resumen de memoria',
  budget_paused: 'Pausa por presupuesto',
  openings_batch: 'Aperturas en paralelo',
  started: 'Iniciado',
  fallback: 'En serie',
  // Document ingestion errors.
  corrupted: 'Archivo dañado',
  unsupported: 'Formato no admitido',
  scanned: 'Documento escaneado sin texto',
  too_large: 'Documento demasiado grande',
  embedding_failed: 'Fallo al calcular los embeddings',
  index_failed: 'Fallo al indexar',
  // External web sources (kinds never imply the content is true).
  primary_source: 'Fuente primaria',
  official_statistics: 'Estadística oficial',
  legislation: 'Legislación',
  party_publication: 'Publicación de un partido',
  journalism: 'Periodismo',
  opinion: 'Opinión',
  external_only: 'Basado solo en fuentes externas',
  already_promoted: 'La fuente ya está en el corpus local',
  duplicate: 'Contenido ya guardado como otro documento',
  upload: 'Subido por el usuario',
  web: 'Búsqueda web',
}

function known(code: string): boolean {
  return Object.hasOwn(CODE_LABELS, code)
}

// A `prefix:detail` code is labelled when both parts are.
export function hasCodeLabel(code: string): boolean {
  return code.split(':').every(known)
}

function single(code: string): string {
  return known(code) ? CODE_LABELS[code] : code
}

// `prefix:detail` codes (`llm_failed:timeout`) read «prefix: detail»;
// each part falls back to itself when unknown. Never throws.
export function codeLabel(code: string): string {
  const separator = code.indexOf(':')
  if (separator <= 0) return single(code)
  const prefix = code.slice(0, separator)
  const detail = code.slice(separator + 1)
  return `${single(prefix)}: ${single(detail)}`
}

// Spanish explanation of an analytics metric without a persisted
// source; the server's English `reason` when the metric is unknown.
const UNAVAILABLE_REASONS: Record<string, string> = {
  provider_billed_cost:
    'Las facturas de los proveedores no se guardan; el coste informado ' +
    'aplica la tabla de precios de Ágora a los tokens que informó el ' +
    'proveedor.',
  failed_vs_cancelled_split:
    'Las llamadas fallidas, canceladas o con tiempo agotado se guardan con ' +
    'un mismo estado; se muestran juntas como «fallidas o canceladas».',
}

export function unavailableReason(metric: string, reason: string): string {
  return Object.hasOwn(UNAVAILABLE_REASONS, metric)
    ? UNAVAILABLE_REASONS[metric]
    : reason
}
