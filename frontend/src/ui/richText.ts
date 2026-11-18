// Splits intervention text into plain text, `@HANDLE` mentions of the
// debate participants, the `[sin verificar]` / `[hipotético]` labels and
// the `[RECTIFICO V-…]` / `[RECONOZCO V-…]` resolution markers.

import type { Party } from '../api/types.ts'

export interface MentionTarget {
  acronym: string
  name: string
  color: string
}

export type ContentToken =
  | { kind: 'text'; text: string }
  | { kind: 'unverified'; text: string }
  | { kind: 'hypothetical'; text: string }
  | { kind: 'mention'; text: string; target: MentionTarget }
  // `ref` is normalized (`V-` + lowercase hex).
  | {
      kind: 'resolution'
      text: string
      resolution: 'corrected' | 'acknowledged'
      ref: string
    }

const LABELS = /(\[sin verificar\]|\[hipotético\])/i
// Mirrors `orchestration/corrections.py` (case-insensitive, spaces
// tolerated inside the brackets).
const RESOLUTION_MARKER =
  /\[\s*(RECTIFICO|RECONOZCO)\s+V\s*-\s*([0-9a-f]{6,64})\s*\]/gi
// Mirrors the backend: a case-sensitive whole token, not part of a word
// or of an e-mail address.
const MENTION = /(?<![\p{L}\p{N}_@])@([A-Z][A-Z0-9]{1,9})(?![\p{L}\p{N}_])/gu

// Participants by mention handle.
export function mentionTargets(
  participants: Party[],
): Map<string, MentionTarget> {
  return new Map(
    participants.map((p) => [
      p.acronym,
      { acronym: p.acronym, name: p.name, color: p.color },
    ]),
  )
}

function pushText(tokens: ContentToken[], text: string) {
  if (text === '') {
    return
  }
  const last = tokens.at(-1)
  if (last?.kind === 'text') {
    last.text += text
  } else {
    tokens.push({ kind: 'text', text })
  }
}

function tokenizeMentions(
  tokens: ContentToken[],
  text: string,
  targets: Map<string, MentionTarget>,
) {
  let cursor = 0
  for (const match of text.matchAll(MENTION)) {
    const target = targets.get(match[1])
    if (target === undefined) {
      continue
    }
    pushText(tokens, text.slice(cursor, match.index))
    tokens.push({ kind: 'mention', text: match[0], target })
    cursor = match.index + match[0].length
  }
  pushText(tokens, text.slice(cursor))
}

function tokenizeMarkers(
  tokens: ContentToken[],
  text: string,
  targets: Map<string, MentionTarget>,
) {
  let cursor = 0
  for (const match of text.matchAll(RESOLUTION_MARKER)) {
    tokenizeMentions(tokens, text.slice(cursor, match.index), targets)
    tokens.push({
      kind: 'resolution',
      text: match[0],
      resolution:
        match[1].toUpperCase() === 'RECTIFICO' ? 'corrected' : 'acknowledged',
      ref: `V-${match[2].toLowerCase()}`,
    })
    cursor = match.index + match[0].length
  }
  tokenizeMentions(tokens, text.slice(cursor), targets)
}

export function tokenizeContent(
  content: string,
  targets: Map<string, MentionTarget>,
): ContentToken[] {
  const tokens: ContentToken[] = []
  content.split(LABELS).forEach((part, index) => {
    if (index % 2 === 0) {
      tokenizeMarkers(tokens, part, targets)
    } else if (part.toLowerCase() === '[sin verificar]') {
      tokens.push({ kind: 'unverified', text: part })
    } else {
      tokens.push({ kind: 'hypothetical', text: part })
    }
  })
  return tokens
}

// Normalized refs (`V-` + lowercase hex) of the resolution markers still
// present in historical content.
export function markerRefs(content: string): Set<string> {
  return new Set(
    [...content.matchAll(RESOLUTION_MARKER)].map(
      (match) => `V-${match[2].toLowerCase()}`,
    ),
  )
}
