import type { ReactNode } from 'react'
import { formatDuration, formatEur } from '../api/format.ts'
import type {
  DebateAnalytics,
  GlobalAnalytics,
  Party,
  SearchUsage,
  UnavailableMetric,
  UsageTotals,
} from '../api/types.ts'
import { PURPOSE_LABELS } from '../debate/labels.ts'
import { codeLabel, unavailableReason } from '../ui/reasonLabels.ts'
import { PartyBadge } from './PartyBadge.tsx'

// Analytics are read from persisted records: a missing figure is shown
// as «No disponible», never computed or replaced by zero.
const NOT_AVAILABLE = 'No disponible'

const NUMBER = new Intl.NumberFormat('es-ES')

function count(value: number | null): string {
  return value === null ? NOT_AVAILABLE : NUMBER.format(value)
}

function eur(value: string | null): string {
  return value === null ? NOT_AVAILABLE : formatEur(value)
}

function latency(value: number | null): string {
  return value === null ? NOT_AVAILABLE : `${NUMBER.format(Math.round(value))} ms`
}

function rate(value: number | null): string {
  return value === null ? NOT_AVAILABLE : `${Math.round(value * 100)} %`
}

function duration(seconds: number | null): string {
  return seconds === null ? NOT_AVAILABLE : formatDuration(seconds)
}

// System roles are the call purposes; spokesperson turns read better
// as such in a cost table.
function roleLabel(role: string): string {
  if (role === 'intervention') return 'Intervenciones de los portavoces'
  return PURPOSE_LABELS[role] ?? codeLabel(role)
}

function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="analytics-facts">
      {items.map(([term, value]) => (
        <div key={term}>
          <dt>{term}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function TokensTable({ usage }: { usage: UsageTotals }) {
  return (
    <table className="diagnostics-table" aria-label="Tokens">
      <thead>
        <tr>
          <th scope="col">Origen</th>
          <th scope="col">Tokens de entrada</th>
          <th scope="col">Tokens de salida</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Informados por el proveedor</td>
          <td>{count(usage.reported_input_tokens)}</td>
          <td>{count(usage.reported_output_tokens)}</td>
        </tr>
        <tr>
          <td>
            {'Estimados por Ágora' +
              ` (${count(usage.calls_without_reported_usage)} llamadas sin` +
              ' uso informado)'}
          </td>
          <td>{count(usage.estimated_input_tokens)}</td>
          <td>{count(usage.estimated_output_tokens)}</td>
        </tr>
      </tbody>
    </table>
  )
}

export interface UsageRow {
  key: string
  // One cell per leading column (e.g. provider and model).
  cells: ReactNode[]
  usage: UsageTotals
}

// Plain table plus a bar proportional to the row's share of the
// largest cost in the table; rows keep the order they are given.
function UsageTable({
  label,
  headers,
  rows,
}: {
  label: string
  headers: string[]
  rows: UsageRow[]
}) {
  if (rows.length === 0) {
    return <p className="hint">{`${label}: sin llamadas registradas.`}</p>
  }
  const max = Math.max(...rows.map((row) => Number(row.usage.cost_eur) || 0))
  return (
    <div className="table-scroll">
      <table className="diagnostics-table" aria-label={label}>
        <thead>
          <tr>
            {headers.map((header) => (
              <th key={header} scope="col">
                {header}
              </th>
            ))}
            <th scope="col">Llamadas</th>
            <th scope="col">Fallidas o canceladas</th>
            <th scope="col">Tokens informados (entrada / salida)</th>
            <th scope="col">Tokens estimados (entrada / salida)</th>
            <th scope="col">Coste informado</th>
            <th scope="col">Coste estimado</th>
            <th scope="col">Coste total</th>
            <th scope="col">Latencia media</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ key, cells, usage }) => {
            const share = max > 0 ? (Number(usage.cost_eur) / max) * 100 : 0
            return (
              <tr key={key}>
                {cells.map((cell, index) => (
                  <td key={index}>{cell}</td>
                ))}
                <td>{count(usage.calls)}</td>
                <td>{count(usage.failed_or_cancelled_calls)}</td>
                <td>
                  {usage.reported_input_tokens === null
                    ? NOT_AVAILABLE
                    : `${count(usage.reported_input_tokens)} / ` +
                      count(usage.reported_output_tokens)}
                </td>
                <td>
                  {`${count(usage.estimated_input_tokens)} / ` +
                    count(usage.estimated_output_tokens)}
                </td>
                <td>{eur(usage.reported_cost_eur)}</td>
                <td>{eur(usage.estimated_cost_eur)}</td>
                <td>
                  {eur(usage.cost_eur)}
                  <span
                    className="cost-bar"
                    aria-hidden="true"
                    style={{ width: `${Math.round(share)}%` }}
                  />
                </td>
                <td>{latency(usage.avg_latency_ms)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function Unavailable({ items }: { items: UnavailableMetric[] }) {
  if (items.length === 0) return null
  return (
    <>
      <h4>Métricas no disponibles</h4>
      <ul className="analytics-unavailable" aria-label={NOT_AVAILABLE}>
        {items.map((item) => (
          <li key={item.metric}>
            <strong>{`${NOT_AVAILABLE}: ${codeLabel(item.metric)}.`}</strong>{' '}
            {unavailableReason(item.metric, item.reason)}
          </li>
        ))}
      </ul>
    </>
  )
}

const ESTIMATE_NOTE =
  'El coste informado aplica los precios de Ágora a los tokens que ' +
  'informó el proveedor; el estimado corresponde a llamadas sin uso ' +
  'informado. Ambos se muestran por separado y suman el total.'

export function GlobalAnalyticsView({ data }: { data: GlobalAnalytics }) {
  const { usage } = data
  return (
    <section className="analytics" aria-labelledby="analytics-global-title">
      <h3 id="analytics-global-title">Resumen global</h3>
      <Facts
        items={[
          ['Gasto total', eur(data.total_cost_eur)],
          ['Modelos de lenguaje', eur(usage.cost_eur)],
          ['Búsqueda web', eur(data.search.cost_eur)],
          ['Coste con uso informado por el proveedor', eur(usage.reported_cost_eur)],
          ['Coste estimado por Ágora', eur(usage.estimated_cost_eur)],
          ['Peticiones al modelo', count(usage.calls)],
          ['Búsquedas web realizadas', count(data.search.requests)],
          [
            'Debates completados',
            `${count(data.completed_debates)} de ${count(data.debates)}`,
          ],
          [
            'Coste medio por debate completado',
            eur(data.avg_cost_per_completed_debate_eur),
          ],
          ['Duración media', duration(data.avg_duration_seconds)],
        ]}
      />
      <p className="hint">{ESTIMATE_NOTE}</p>
      <TokensTable usage={usage} />
      <h4>Coste por función</h4>
      <UsageTable
        label="Coste por función"
        headers={['Función']}
        rows={data.by_role.map((row) => ({
          key: row.role,
          cells: [roleLabel(row.role)],
          usage: row,
        }))}
      />
      <h4>Coste por proveedor y modelo</h4>
      <UsageTable
        label="Coste por proveedor y modelo"
        headers={['Proveedor', 'Modelo']}
        rows={data.by_model.map((row) => ({
          key: `${row.provider}:${row.model}`,
          cells: [row.provider, row.model],
          usage: row,
        }))}
      />
      <Unavailable items={data.unavailable} />
    </section>
  )
}

function SearchFacts({ search }: { search: SearchUsage }) {
  return (
    <Facts
      items={[
        ['Búsquedas', count(search.requests)],
        ['Búsquedas fallidas o canceladas', count(search.failed_or_cancelled_requests)],
        ['Búsquedas pendientes', count(search.pending_requests)],
        [
          'Por proveedor',
          search.by_provider.length === 0
            ? '—'
            : search.by_provider
                .map(
                  (p) =>
                    `${p.provider}: ${count(p.requests)} (${eur(p.cost_eur)})`,
                )
                .join(', '),
        ],
      ]}
    />
  )
}

function repetitionText(data: DebateAnalytics): string {
  const kinds = Object.entries(data.coordination.repetition_by_kind)
  const total = count(data.coordination.repetition_events)
  if (kinds.length === 0) return total
  const detail = kinds
    .map(([kind, n]) => `${codeLabel(kind)}: ${count(n)}`)
    .join(', ')
  return `${total} (${detail})`
}

interface DebateAnalyticsViewProps {
  data: DebateAnalytics
  parties: Party[]
  // The debate's party order; spokespersons are listed in it, never
  // ranked by cost.
  partyOrder: string[]
}

export function DebateAnalyticsView({
  data,
  parties,
  partyOrder,
}: DebateAnalyticsViewProps) {
  const { usage, retrieval, verification, coordination } = data
  const position = (id: string) => {
    const index = partyOrder.indexOf(id)
    return index === -1 ? partyOrder.length : index
  }
  const byParty = [...data.by_party].sort(
    (a, b) => position(a.party_id) - position(b.party_id),
  )
  return (
    <section className="analytics" aria-labelledby="analytics-debate-title">
      <h3 id="analytics-debate-title">Analítica del debate</h3>
      <Facts
        items={[
          ['Estado', codeLabel(data.status)],
          ['Duración', duration(data.duration_seconds)],
          ['Gasto total', eur(data.total_cost_eur)],
          ['Modelos de lenguaje', eur(usage.cost_eur)],
          ['Búsqueda web', eur(data.search.cost_eur)],
          ['Coste con uso informado por el proveedor', eur(usage.reported_cost_eur)],
          ['Coste estimado por Ágora', eur(usage.estimated_cost_eur)],
          ['Llamadas al modelo', count(usage.calls)],
          ['Llamadas fallidas o canceladas', count(usage.failed_or_cancelled_calls)],
          ['Llamadas pendientes', count(usage.pending_calls)],
          ['Latencia media', latency(usage.avg_latency_ms)],
        ]}
      />
      <p className="hint">{ESTIMATE_NOTE}</p>
      <TokensTable usage={usage} />
      <h4>Coste por portavoz</h4>
      <UsageTable
        label="Coste por portavoz"
        headers={['Partido']}
        rows={byParty.map((row) => {
          const party = parties.find((p) => p.id === row.party_id)
          return {
            key: row.party_id,
            cells: [
              party === undefined ? (
                row.party_id
              ) : (
                <PartyBadge
                  name={party.name}
                  acronym={party.acronym}
                  color={party.color}
                />
              ),
            ],
            usage: row,
          }
        })}
      />
      <h4>Coste por función</h4>
      <UsageTable
        label="Coste por función"
        headers={['Función']}
        rows={data.by_role.map((row) => ({
          key: row.role,
          cells: [roleLabel(row.role)],
          usage: row,
        }))}
      />
      <h4>Coste por ronda</h4>
      <UsageTable
        label="Coste por ronda"
        headers={['Ronda']}
        rows={data.by_round.map((row) => ({
          key: String(row.round_number),
          cells: [`Ronda ${row.round_number}`],
          usage: row,
        }))}
      />
      <h4>Búsqueda web externa</h4>
      <SearchFacts search={data.search} />
      <h4>Recuperación de documentos</h4>
      <Facts
        items={[
          ['Consultas', count(retrieval.queries)],
          ['Latencia media de recuperación', latency(retrieval.avg_latency_ms)],
          ['Pasajes recuperados', count(retrieval.passages_retrieved)],
          ['Consultas sin resultados', count(retrieval.queries_without_results)],
          ['Aciertos de la caché de recuperación', rate(retrieval.cache_hit_rate)],
        ]}
      />
      <h4>Verificación</h4>
      <Facts
        items={[
          ['Intentos de verificación', count(verification.attempts)],
          ['Veredictos', count(verification.verdicts)],
          ['Aciertos de la caché de verificación', rate(verification.cache_hit_rate)],
          [
            'Extracciones de afirmaciones reutilizadas',
            count(verification.extraction_cache_hits),
          ],
        ]}
      />
      <h4>Coordinación</h4>
      <Facts
        items={[
          [
            'Selecciones deterministas / con modelo',
            `${count(coordination.deterministic_selections)} / ` +
              count(coordination.llm_assisted_selections),
          ],
          ['Fallos del coordinador (se mantuvo la regla)', count(coordination.llm_fallbacks)],
          ['Repeticiones detectadas', repetitionText(data)],
          [
            'Resúmenes de memoria válidos / descartados',
            `${count(coordination.summaries_valid)} / ` +
              count(coordination.summaries_rejected),
          ],
          [
            'Intervenciones por resumen',
            coordination.interventions_per_summary === null
              ? NOT_AVAILABLE
              : NUMBER.format(
                  Math.round(coordination.interventions_per_summary * 10) / 10,
                ),
          ],
        ]}
      />
      <Unavailable items={data.unavailable} />
    </section>
  )
}
