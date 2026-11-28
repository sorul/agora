import { formatEur } from '../api/format.ts'
import type {
  CoordinatorDecision,
  DebateDiagnostics,
  DiagnosticWarning,
  Party,
} from '../api/types.ts'
import {
  DECISION_REASON_LABELS,
  PURPOSE_LABELS,
  SYSTEM_AGENT_LABELS,
  WARNING_KIND_LABELS,
} from '../debate/labels.ts'
import { codeLabel } from '../ui/reasonLabels.ts'

export type DiagnosticsLoad =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'loaded'; data: DebateDiagnostics }

interface DiagnosticsPanelProps {
  load: DiagnosticsLoad
  participants: Party[]
  onRefresh: () => void
  // A refresh is in flight while older data stays on screen.
  refreshing?: boolean
  // Downloads the structured diagnostic export (JSON) when given.
  onExport?: () => void
  exporting?: boolean
  exportError?: string | null
}

const NUMBER = new Intl.NumberFormat('es-ES')

function count(value: number): string {
  return NUMBER.format(value)
}

function agentLabel(agentId: string | null, parties: Party[]): string {
  if (agentId === null) return '—'
  const party = parties.find((p) => p.id === agentId)
  if (party !== undefined) return `@${party.acronym}`
  return SYSTEM_AGENT_LABELS[agentId] ?? agentId
}

function purposeLabel(purpose: string): string {
  return PURPOSE_LABELS[purpose] ?? purpose
}

function modelUse(decision: CoordinatorDecision): string {
  if (decision.llm_used) return 'Usado'
  if (decision.fallback_reason !== null) {
    return `Regla mantenida (${codeLabel(decision.fallback_reason)})`
  }
  return decision.llm_called ? 'Consultado, sin cambio' : 'No consultado'
}

// Moderator diagnostics: plain tables, no charts. Never transcript text.
export function DiagnosticsPanel({
  load,
  participants,
  onRefresh,
  refreshing = false,
  onExport,
  exporting = false,
  exportError = null,
}: DiagnosticsPanelProps) {
  return (
    <div className="diagnostics-body">
      <button
        type="button"
        className="secondary"
        onClick={onRefresh}
        disabled={load.status === 'loading' || refreshing}
      >
        Actualizar
      </button>
      {onExport !== undefined && (
        <>
          {' '}
          <button
            type="button"
            className="secondary"
            onClick={onExport}
            disabled={exporting}
            aria-describedby="diagnostics-export-help"
          >
            {exporting ? 'Exportando…' : 'Exportar diagnóstico'}
          </button>
          <p id="diagnostics-export-help" className="hint">
            Archivo JSON técnico para investigar fallos: identificadores,
            eventos, errores, modelos, tokens y costes. No incluye
            credenciales, prompts ni el texto de los documentos.
          </p>
          {exportError !== null && (
            <p className="alert alert-error" role="alert">
              {`No se pudo exportar el diagnóstico: ${exportError}`}
            </p>
          )}
        </>
      )}
      {load.status === 'loading' && (
        <p role="status">Cargando diagnóstico…</p>
      )}
      {load.status === 'error' && (
        <p className="alert alert-error" role="alert">
          {`No se pudo cargar el diagnóstico: ${load.message}`}
        </p>
      )}
      {load.status === 'loaded' && (
        <Tables data={load.data} participants={participants} />
      )}
    </div>
  )
}

function Tables({
  data,
  participants,
}: {
  data: DebateDiagnostics
  participants: Party[]
}) {
  const { caches } = data
  return (
    <>
      <h4>Uso de tokens y coste por participante</h4>
      {data.usage.length === 0 ? (
        <p className="hint">Todavía no hay llamadas al modelo.</p>
      ) : (
        <table className="diagnostics-table" aria-label="Uso por agente">
          <thead>
            <tr>
              <th scope="col">Agente</th>
              <th scope="col">Función</th>
              <th scope="col">Llamadas</th>
              <th scope="col">Tokens entrada</th>
              <th scope="col">Tokens salida</th>
              <th scope="col">Coste</th>
              <th scope="col">Latencia media</th>
            </tr>
          </thead>
          <tbody>
            {data.usage.map((row) => (
              <tr key={`${row.agent_id}:${row.purpose}`}>
                <td>
                  {agentLabel(row.agent_id, participants)}
                  {row.system_agent && (
                    <span className="meta"> (sistema)</span>
                  )}
                </td>
                <td>{purposeLabel(row.purpose)}</td>
                <td>
                  {count(row.calls)}
                  {row.incomplete_calls > 0 &&
                    ` (${count(row.incomplete_calls)} incompletas)`}
                </td>
                <td>{count(row.prompt_tokens)}</td>
                <td>{count(row.completion_tokens)}</td>
                <td>{formatEur(row.cost_eur)}</td>
                <td>
                  {row.avg_latency_ms === null
                    ? '—'
                    : `${count(Math.round(row.avg_latency_ms))} ms`}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h4>Totales por función</h4>
      <table className="diagnostics-table" aria-label="Totales por función">
        <thead>
          <tr>
            <th scope="col">Función</th>
            <th scope="col">Llamadas</th>
            <th scope="col">Tokens entrada</th>
            <th scope="col">Tokens salida</th>
            <th scope="col">Coste</th>
          </tr>
        </thead>
        <tbody>
          {[...data.by_purpose, data.total].map((row) => (
            <tr key={row.purpose}>
              <td>
                {row.purpose === 'total' ? 'Total' : purposeLabel(row.purpose)}
              </td>
              <td>{count(row.calls)}</td>
              <td>{count(row.prompt_tokens)}</td>
              <td>{count(row.completion_tokens)}</td>
              <td>{formatEur(row.cost_eur)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h4>Cachés</h4>
      <ul className="diagnostics-caches" aria-label="Cachés">
        <li>
          {`Recuperación: ${count(caches.retrieval_cache_hits)} aciertos` +
            ` de ${count(caches.retrieval_searches)} búsquedas`}
        </li>
        <li>
          {`Verificación: ${count(caches.verification_cache_hits)}` +
            ' veredictos reutilizados en' +
            ` ${count(caches.verification_attempts)} intentos`}
        </li>
        <li>
          {'Extracción de afirmaciones:' +
            ` ${count(caches.extraction_cache_hits)} reutilizadas`}
        </li>
      </ul>
      <h4>{`Decisiones del coordinador (últimas ${data.limit})`}</h4>
      {data.decisions.length === 0 ? (
        <p className="hint">Sin decisiones registradas.</p>
      ) : (
        <table
          className="diagnostics-table"
          aria-label="Decisiones del coordinador"
        >
          <thead>
            <tr>
              <th scope="col">Ronda</th>
              <th scope="col">Turno</th>
              <th scope="col">Seleccionado</th>
              <th scope="col">Motivo</th>
              <th scope="col">Candidatos</th>
              <th scope="col">Modelo</th>
              <th scope="col">Nota</th>
            </tr>
          </thead>
          <tbody>
            {data.decisions.map((d) => (
              <tr key={d.id}>
                <td>{d.round_number ?? '—'}</td>
                <td>{d.sequence ?? '—'}</td>
                <td>{agentLabel(d.selected, participants)}</td>
                <td>
                  {d.reason === null
                    ? '—'
                    : (DECISION_REASON_LABELS[d.reason] ?? codeLabel(d.reason))}
                </td>
                <td>
                  {d.eligible
                    .map((id) => agentLabel(id, participants))
                    .join(', ') || '—'}
                </td>
                <td>{modelUse(d)}</td>
                <td>{d.note ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h4>{`Avisos (últimos ${data.limit})`}</h4>
      {data.warnings.length === 0 ? (
        <p className="hint">Sin avisos.</p>
      ) : (
        <table className="diagnostics-table" aria-label="Avisos">
          <thead>
            <tr>
              <th scope="col">Ronda</th>
              <th scope="col">Aviso</th>
              <th scope="col">Agente</th>
              <th scope="col">Motivo</th>
            </tr>
          </thead>
          <tbody>
            {data.warnings.map((w) => (
              <tr key={w.id}>
                <td>{w.round_number ?? '—'}</td>
                <td>{warningLabel(w)}</td>
                <td>{agentLabel(w.agent_id, participants)}</td>
                <td>{w.reason === null ? '—' : codeLabel(w.reason)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

function warningLabel(warning: DiagnosticWarning): string {
  const label = WARNING_KIND_LABELS[warning.kind] ?? warning.kind
  return warning.detail === null
    ? label
    : `${label} (${codeLabel(warning.detail)})`
}
