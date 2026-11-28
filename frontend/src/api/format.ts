// Display helpers for the Spanish locale.

// Formats a decimal euro string (e.g. `0.0123`) as `0,0123 €`. Kept as
// string manipulation so tiny amounts are never rounded.
export function formatEur(amount: string): string {
  return `${amount.replace('.', ',')} €`
}

// Accepts `0,5` or `0.5` from a form field and returns a decimal string.
export function parseEurInput(value: string): string {
  return value.trim().replace(',', '.')
}

// `programa.pdf · pág. 4 · Movilidad`; the page only when it is known.
export function sourceReference(
  filename: string,
  page: number | null,
  section: string | null,
): string {
  return [filename, page === null ? null : `pág. ${page}`, section]
    .filter((part): part is string => part !== null && part !== '')
    .join(' · ')
}

// `45 s`, `12 min 5 s`, `1 h 2 min`; `—` when unknown.
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return '—'
  const total = Math.max(0, Math.round(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  if (hours > 0) return `${hours} h ${minutes} min`
  if (minutes > 0) return `${minutes} min ${rest} s`
  return `${rest} s`
}

const DATE_TIME = new Intl.DateTimeFormat('es-ES', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

// An ISO timestamp in local time: `17/11/2026, 11:00`.
export function formatDateTime(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : DATE_TIME.format(date)
}
