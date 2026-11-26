// Pydantic prefixes validator messages; the Spanish text follows.
export function cleanServerMessage(message: string): string {
  return message.replace(/^Value error, /, '')
}
