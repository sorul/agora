// Spanish labels for codes sent by the backend.

import type {
  ChallengeKind,
  ClaimKind,
  ClaimResolution,
  DebateStatus,
  DirectedQuestionStatus,
  DocumentFormat,
  DocumentStatus,
  EvidenceRelation,
  EvidenceStatus,
  FindingFlag,
  GroundingMode,
  IngestAction,
  InterventionKind,
  DiagnosticWarningKind,
  ModeratorMessageKind,
  RepetitionKind,
  RoundVerificationStatus,
  SourceType,
  Uncertainty,
  VerificationStatus,
} from '../api/types.ts'
import type { CommandType } from './protocol.ts'

export const STATUS_LABELS: Record<DebateStatus, string> = {
  created: 'Preparado',
  running: 'En curso',
  pausing: 'Pausando…',
  paused: 'En pausa',
  stopped: 'Detenido',
  finished: 'Finalizado',
  failed: 'Con errores',
  interrupted: 'Interrumpido',
  awaiting_verification: 'Esperando decisión sobre la verificación',
}

export const KIND_LABELS: Record<InterventionKind, string> = {
  opening: 'Apertura',
  reply: 'Réplica',
  moderator: 'Moderación',
  topic_change: 'Cambio de tema',
}

const AWAITING_EXPLANATION =
  'La verificación de una ronda no se completó. El debate no continuará ' +
  'hasta que el moderador decida reintentarla o continuar sin verificar.'

// Used when the status came from a snapshot, which carries only the code.
const REASON_LABELS: Record<string, string> = {
  moderator_stop: 'El moderador ha detenido el debate.',
  moderator_pause: 'Debate en pausa por el moderador.',
  auto_pause:
    'Pausa automática tras la intervención. Pulsa Reanudar para continuar.',
  moderator_ended:
    'Ronda cerrada y verificada. Fija la siguiente pregunta o pulsa ' +
    'Reanudar para empezar la siguiente ronda.',
  server_shutdown: 'El servidor se ha detenido y el debate se interrumpió.',
  budget_exhausted: 'Debate en pausa: se ha alcanzado el presupuesto máximo.',
  pricing_unavailable:
    'Debate en pausa: no se conoce el precio del modelo de lenguaje.',
  llm_timeout: 'El modelo de lenguaje no respondió a tiempo.',
  llm_authentication: 'El proveedor del modelo de lenguaje rechazó las credenciales.',
  llm_rate_limit: 'El proveedor del modelo de lenguaje limitó las peticiones.',
  internal_error: 'Se produjo un error interno y el debate se detuvo.',
  verification_failed: AWAITING_EXPLANATION,
}

// Startup recovery records `server_crash`, optionally with a `:detail`
// suffix (e.g. `server_crash:checkpoint_mismatch`).
const CRASH_REASON_PREFIX = 'server_crash'
const CRASH_LABEL =
  'El debate se interrumpió por un cierre inesperado del servidor.'

// Shown when an ended debate carries neither message nor reason, so the
// outcome is never left unexplained.
export const STATUS_EXPLANATIONS: Partial<Record<DebateStatus, string>> = {
  pausing:
    'Pausando: se está cancelando la intervención en curso; no se guardará.',
  paused: 'Debate en pausa.',
  stopped: 'El debate se ha detenido.',
  failed: 'El debate terminó con errores.',
  interrupted: CRASH_LABEL,
  awaiting_verification: AWAITING_EXPLANATION,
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

// What each mode means, shown next to its radio in the setup form.
export const GROUNDING_MODE_DESCRIPTIONS: Record<GroundingMode, string> = {
  documentary:
    'Los portavoces se basan en los documentos subidos (programas, etc.), ' +
    'citan sus fuentes y cada ronda se verifica con un verificador ' +
    'independiente. Requiere al menos un documento indexado.',
  simulation:
    'Sin documentos: el modelo improvisa las posturas de cada partido, ' +
    'marcadas como [hipotético]. No hay citas ni verificación. Útil solo ' +
    'para probar la mecánica del debate.',
}

export const EVIDENCE_STATUS_LABELS: Record<EvidenceStatus, string> = {
  supported: 'Con respaldo documental',
  unsupported: 'Sin respaldo documental',
  no_evidence: 'Sin evidencia disponible',
}

// Citation validation only: a marker points to a passage retrieved for
// that turn. Not to be confused with the independent fact-check below.
export const CITATION_VALIDATION_TITLE = 'Validación de citas'

// Independent fact-check of a round (Phase 3).
export const FACT_CHECK_NOTE =
  'Evaluación independiente basada únicamente en los documentos ' +
  'disponibles. Una cita válida no implica que la afirmación esté ' +
  'respaldada.'

export function roundVerificationLabel(
  status: RoundVerificationStatus,
  mode: GroundingMode,
): string {
  switch (status) {
    case 'pending':
      return 'Verificando…'
    case 'completed':
      return 'Completada'
    case 'failed':
      return 'No disponible (fallo)'
    case 'paused':
      return 'En pausa por presupuesto'
    case 'cancelled':
      return 'Cancelada'
    case 'not_applicable':
      return mode === 'simulation'
        ? 'No aplica en modo simulación'
        : 'No aplica: verificación desactivada'
    case 'skipped':
      return 'Continuada sin verificación'
  }
}

// Outcome of one verification attempt.
export const ATTEMPT_STATUS_LABELS: Record<RoundVerificationStatus, string> = {
  pending: 'En curso',
  completed: 'Completado',
  failed: 'Fallido',
  paused: 'Sin presupuesto',
  cancelled: 'Cancelado',
  not_applicable: 'No aplica',
  skipped: 'Omitido',
}

const VERIFICATION_ERROR_LABELS: Record<string, string> = {
  invalid_output: 'El verificador devolvió una respuesta no válida.',
  truncated_output:
    'La respuesta del verificador se cortó por falta de espacio; ' +
    'reintenta la verificación.',
  llm_error: 'El modelo de lenguaje del verificador no respondió correctamente.',
  external_source_disabled:
    'La verificación necesitaba una fuente externa y están desactivadas.',
  internal_error: 'Se produjo un error interno durante la verificación.',
  timeout: 'El verificador superó el tiempo máximo.',
  budget: 'Presupuesto insuficiente para verificar.',
  interrupted:
    'La verificación se interrumpió por un cierre inesperado del servidor.',
}

// Errors look like `code` or `code: detail` (e.g.
// `invalid_output: claim_extraction`); only the code is translated.
export function verificationErrorLabel(error: string | null): string | null {
  if (error === null) {
    return null
  }
  const code = error.split(':', 1)[0].trim()
  return VERIFICATION_ERROR_LABELS[code] ?? `Motivo: ${error}`
}

export const VERIFICATION_STATUS_LABELS: Record<VerificationStatus, string> = {
  supported: 'Respaldada',
  contradicted: 'Contradicha',
  insufficient_evidence: 'Evidencia insuficiente',
  not_verifiable: 'No verificable',
}

// A claim the verifier returned no verdict for.
export const NO_VERDICT_LABEL = 'Sin resultado'

export const CLAIM_KIND_LABELS: Record<ClaimKind, string> = {
  factual: 'Hecho verificable',
  party_position: 'Posición política',
  prediction: 'Predicción',
  opinion: 'Opinión',
  rhetorical: 'Expresión retórica',
}

export const UNCERTAINTY_LABELS: Record<Uncertainty, string> = {
  low: 'baja',
  medium: 'media',
  high: 'alta',
}

export const EVIDENCE_RELATION_LABELS: Record<EvidenceRelation, string> = {
  supports: 'Respalda',
  contradicts: 'Contradice',
  context: 'Contexto',
}

// Status of a contradicted claim across later rounds.
export const RESOLUTION_LABELS: Record<ClaimResolution, string> = {
  open: 'Pendiente',
  acknowledged: 'Reconocida sin rectificar',
  corrected: 'Rectificada',
}

// Chip of a `[RECTIFICO V-…]` / `[RECONOZCO V-…]` marker.
// Chips of the `[RECTIFICO V-…]` markers still present in historical
// interventions.
export const MARKER_LABELS: Record<'corrected' | 'acknowledged', string> = {
  corrected: 'Rectificación',
  acknowledged: 'Reconocimiento',
}

// Chips of the natural-language corrections of newer interventions.
export const CORRECTION_LABELS: Record<'corrected' | 'acknowledged', string> =
  {
    corrected: 'Rectificación de',
    acknowledged: 'Reconocimiento de',
  }

export const FINDING_FLAG_LABELS: Record<FindingFlag, string> = {
  temporal_conflict: 'Conflicto temporal entre versiones',
  undated_source: 'Fuente sin fecha',
  multiple_versions: 'Existen otras versiones de la fuente — revisar',
}

// Unknown flags from a newer server are shown as they are.
export function findingFlagLabel(flag: string): string {
  return FINDING_FLAG_LABELS[flag as FindingFlag] ?? `Aviso: ${flag}`
}

// `publicado: 2023-05-10 · versión v2`; a missing date is explicit.
export function sourceDateText(
  publicationDate: string | null,
  version: string | null,
): string {
  const date =
    publicationDate === null
      ? 'fecha desconocida'
      : `publicado: ${publicationDate}`
  return version === null ? date : `${date} · versión ${version}`
}

// Document metadata (Phase 3.1).
export const METADATA_FIELD_LABELS = {
  publication_date: 'Fecha de publicación',
  effective_date: 'Fecha de vigencia',
  document_version: 'Versión',
  source_title: 'Título de la fuente',
} as const

export const UNKNOWN_DATE_LABEL = 'Fecha desconocida'

// Moderator commands, as the moderator reads them in acks and alerts.
export const COMMAND_LABELS: Record<CommandType, string> = {
  start: 'Iniciar el debate',
  stop: 'Detener el debate',
  pause: 'Pausar',
  resume: 'Reanudar',
  end_round: 'Terminar la ronda',
  retry_verification: 'Reintentar verificación',
  skip_verification: 'Continuar sin verificar',
  moderator_message: 'Mensaje del moderador',
  change_topic: 'Cambio de tema',
  set_budget: 'Cambio de presupuesto',
}

export function commandAcceptedMessage(type: CommandType): string {
  return `Confirmado por el servidor: ${COMMAND_LABELS[type]}.`
}

// Commands whose ack was lost with the connection: they may or may not
// have been applied; the fresh snapshot shows the outcome.
export function commandsUnknownMessage(count: number): string {
  const what = count === 1 ? 'una orden' : `${count} órdenes`
  return (
    `Se perdió la conexión antes de confirmar ${what}; puede que se ` +
    'haya aplicado o no. Se muestra el estado actual del servidor.'
  )
}

export const MESSAGE_KIND_LABELS: Record<ModeratorMessageKind, string> = {
  question: 'Pregunta',
  clarification: 'Aclaración',
  challenge: 'Objeción',
  instruction: 'Instrucción',
}

// Whether an interrupted debate can be resumed, told apart from the crash
// explanation.
export function resumeHint(
  status: DebateStatus,
  reason: string | null,
): string | null {
  if (status !== 'interrupted') {
    return null
  }
  return (reason ?? '').includes('checkpoint_mismatch')
    ? 'El estado guardado no coincide con la transcripción: no se puede ' +
        'reanudar este debate.'
    : 'Puedes reanudarlo con «Reanudar»: continuará desde la última ' +
        'intervención guardada.'
}

// Status line of a directed moderator question.
export const QUESTION_STATUS_LABELS: Record<DirectedQuestionStatus, string> = {
  pending: 'Pendiente de respuesta',
  answered: 'Respondida',
  cancelled: 'Cancelada',
  unanswerable: 'Sin respuesta posible con los límites actuales del debate',
}

// Why a directed question was cancelled; unknown reasons get the generic
// `QUESTION_REASON_UNKNOWN`.
export const QUESTION_REASON_LABELS: Record<string, string> = {
  debate_stopped: 'el debate se detuvo',
  debate_failed: 'el debate falló',
  no_turns_left: 'no quedaban turnos',
}

export const QUESTION_REASON_UNKNOWN = 'sin motivo indicado'


// Kind of a direct challenge between parties.
export const CHALLENGE_KIND_LABELS: Record<ChallengeKind, string> = {
  challenge: 'Reto',
  question: 'Pregunta',
  clarification: 'Aclaración',
  reply_request: 'Petición de réplica',
}

// Badge of a repetition flag (diagnostic; the text never changes).
export const REPETITION_LABELS: Record<RepetitionKind, string> = {
  exact: 'Argumento repetido',
  near_duplicate: 'Argumento repetido',
  circular_exchange: 'Intercambio circular',
  repeated_challenge: 'Reto ya respondido',
}

// Agora's own agents in the diagnostics view.
export const SYSTEM_AGENT_LABELS: Record<string, string> = {
  coordinator: 'Coordinador',
  summarizer: 'Resumidor de memoria',
  fact_checker: 'Verificador',
}

// LLM call purposes in the diagnostics view; unknown ones show verbatim.
export const PURPOSE_LABELS: Record<string, string> = {
  intervention: 'Intervención',
  claim_extraction: 'Extracción de afirmaciones',
  fact_check: 'Verificación',
  coordination: 'Coordinación',
  summary: 'Resumen de memoria',
}

// Why the coordinator gave the turn; unknown reasons show verbatim.
export const DECISION_REASON_LABELS: Record<string, string> = {
  moderator_priority: 'Prioridad del moderador',
  pending_reply: 'Réplica pendiente',
  reply_request: 'Petición de réplica',
  opening: 'Apertura',
  balance: 'Equilibrio de turnos',
  balance_llm: 'Desempate del coordinador',
}

export const WARNING_KIND_LABELS: Record<DiagnosticWarningKind, string> = {
  repetition: 'Repetición',
  challenge_expired: 'Reto caducado',
  challenge_dropped: 'Reto descartado',
  challenge_invalid_target: 'Mención no válida',
  coordinator_fallback: 'Fallo del coordinador (se mantuvo la regla)',
  budget_paused: 'Pausa por presupuesto',
  execution_failed: 'Fallo de ejecución',
  openings_fallback: 'Aperturas en serie',
  memory_rejected: 'Resumen de memoria descartado',
  verification_failed: 'Verificación fallida',
  other: 'Aviso',
}
