import type { FormEvent } from 'react'
import type {
  DebateStatus,
  HistorySort,
  Party,
  SortOrder,
} from '../api/types.ts'
import { STATUS_LABELS } from '../debate/labels.ts'
import type { HistoryFilterValues } from '../ui/historyFilters.ts'
import { partyColorVars } from '../ui/partyColor.ts'

const SORT_LABELS: Record<HistorySort, string> = {
  created_at: 'Fecha de creación',
  duration: 'Duración',
  cost: 'Coste',
}

const ORDER_LABELS: Record<SortOrder, string> = {
  desc: 'Descendente',
  asc: 'Ascendente',
}

interface HistoryFiltersProps {
  values: HistoryFilterValues
  parties: Party[]
  onChange: (values: HistoryFilterValues) => void
  onApply: () => void
  onReset: () => void
}

export function HistoryFilters({
  values,
  parties,
  onChange,
  onApply,
  onReset,
}: HistoryFiltersProps) {
  const set = (patch: Partial<HistoryFilterValues>) =>
    onChange({ ...values, ...patch })
  const toggleParty = (id: string) =>
    set({
      partyIds: values.partyIds.includes(id)
        ? values.partyIds.filter((selected) => selected !== id)
        : [...values.partyIds, id],
    })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    onApply()
  }

  return (
    <form
      className="history-filters"
      role="search"
      aria-label="Filtros del historial"
      onSubmit={submit}
    >
      <div className="field">
        <label htmlFor="history-q">Buscar por título o tema</label>
        <input
          id="history-q"
          type="search"
          value={values.q}
          maxLength={200}
          onChange={(event) => set({ q: event.target.value })}
        />
      </div>
      {parties.length > 0 && (
        <fieldset className="field">
          <legend>Partidos</legend>
          <p className="hint">Se muestran los debates en los que participan todos.</p>
          <ul className="party-list">
            {parties.map((party) => (
              <li key={party.id}>
                <label
                  className="party-option"
                  style={partyColorVars(party.color)}
                >
                  <input
                    type="checkbox"
                    checked={values.partyIds.includes(party.id)}
                    onChange={() => toggleParty(party.id)}
                  />
                  <span className="party-swatch" aria-hidden="true" />
                  <span className="party-option-name">{party.name}</span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
      )}
      <div className="history-filter-row">
        <div className="field">
          <label htmlFor="history-status">Estado</label>
          <select
            id="history-status"
            value={values.status}
            onChange={(event) =>
              set({ status: event.target.value as DebateStatus | '' })
            }
          >
            <option value="">Todos</option>
            {(Object.keys(STATUS_LABELS) as DebateStatus[]).map((status) => (
              <option key={status} value={status}>
                {STATUS_LABELS[status]}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="history-from">Creado desde</label>
          <input
            id="history-from"
            type="date"
            value={values.createdFrom}
            onChange={(event) => set({ createdFrom: event.target.value })}
          />
        </div>
        <div className="field">
          <label htmlFor="history-to">Creado hasta</label>
          <input
            id="history-to"
            type="date"
            value={values.createdTo}
            onChange={(event) => set({ createdTo: event.target.value })}
          />
        </div>
        <div className="field">
          <label htmlFor="history-sort">Ordenar por</label>
          <select
            id="history-sort"
            value={values.sort}
            onChange={(event) =>
              set({ sort: event.target.value as HistorySort })
            }
          >
            {(Object.keys(SORT_LABELS) as HistorySort[]).map((sort) => (
              <option key={sort} value={sort}>
                {SORT_LABELS[sort]}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="history-order">Orden</label>
          <select
            id="history-order"
            value={values.order}
            onChange={(event) =>
              set({ order: event.target.value as SortOrder })
            }
          >
            {(Object.keys(ORDER_LABELS) as SortOrder[]).map((order) => (
              <option key={order} value={order}>
                {ORDER_LABELS[order]}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="history-filter-actions">
        <button type="submit">Aplicar filtros</button>
        <button type="button" className="secondary" onClick={onReset}>
          Limpiar filtros
        </button>
      </div>
    </form>
  )
}
