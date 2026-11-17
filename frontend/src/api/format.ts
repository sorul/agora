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
