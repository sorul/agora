import type { Party } from '../api/types.ts'
import { partyColorVars } from '../ui/partyColor.ts'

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
        {parties.map((party) => {
          const turn = selected.indexOf(party.id)
          const spokesperson = party.spokesperson.display_name
          return (
            <li key={party.id}>
              <label className="party-option" style={partyColorVars(party.color)}>
                <input
                  type="checkbox"
                  checked={turn >= 0}
                  onChange={() => onToggle(party.id)}
                />
                <span className="party-swatch" aria-hidden="true" />
                <span className="party-option-name">{party.name}</span>
                <span className="party-handle">{`@${party.acronym}`}</span>
                {spokesperson !== party.name && (
                  <span className="party-spokesperson">{spokesperson}</span>
                )}
                {turn >= 0 && (
                  <span className="party-turn">{`Turno ${turn + 1}`}</span>
                )}
              </label>
            </li>
          )
        })}
      </ul>
      {error && <p className="field-error">{error}</p>}
    </fieldset>
  )
}
