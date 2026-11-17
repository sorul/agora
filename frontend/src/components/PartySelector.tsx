import type { Party } from '../api/types.ts'

interface PartySelectorProps {
  parties: Party[]
  selected: string[]
  onToggle: (partyId: string) => void
  error?: string
}

export function PartySelector({
  parties,
  selected,
  onToggle,
  error,
}: PartySelectorProps) {
  return (
    <fieldset className="field">
      <legend>Partidos participantes</legend>
      <p className="hint">El orden de selección es el orden de intervención.</p>
      <ul className="party-list">
        {parties.map((party) => (
          <li key={party.id}>
            <label>
              <input
                type="checkbox"
                checked={selected.includes(party.id)}
                onChange={() => onToggle(party.id)}
              />{' '}
              <span className="badge">{party.acronym}</span>{' '}
              {party.spokesperson.display_name} · {party.name}
            </label>
          </li>
        ))}
      </ul>
      {error && <p className="field-error">{error}</p>}
    </fieldset>
  )
}
