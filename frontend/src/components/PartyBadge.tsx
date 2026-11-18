import { partyColorVars } from '../ui/partyColor.ts'

interface PartyBadgeProps {
  name: string
  acronym: string
  color: string
  // Shows the party name (default) or its `@HANDLE`.
  show?: 'name' | 'handle'
}

// Party color always travels with the party's own text.
export function PartyBadge({
  name,
  acronym,
  color,
  show = 'name',
}: PartyBadgeProps) {
  return (
    <span
      className="party-badge"
      style={partyColorVars(color)}
      title={show === 'name' ? `@${acronym}` : name}
    >
      {show === 'name' ? name : `@${acronym}`}
    </span>
  )
}
