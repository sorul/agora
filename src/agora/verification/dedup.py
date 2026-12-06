"""Deterministic equivalence of claims (semantic deduplication, brief §8).

Two claims of the same kind (and target party, checked by the caller)
are equivalent when their content words nearly coincide: accents and
case are folded, function words dropped and each word cut to a short
stem, then the Jaccard similarity of both stem sets must reach
`SIMILARITY`. Guards keep it conservative, because a wrong merge reuses
a verdict for a different proposition:

- the negations (`no`, `nunca`…) and opposing stances (`rechaza`,
  `elimina`, `deroga`…) must coincide;
- the direction of change (`aumentar`/`reducir`, `subió`/`bajó`…)
  counts as a stance and must coincide;
- numbers must coincide; a party position may only omit a year
  (`El programa de 2026 propone X` and `propone X` are one proposal,
  `50 %` and `40 %`, or `50.000 viviendas` and `viviendas`, are not);
- claims with fewer than `MIN_TOKENS` content words must have the same
  stems.

No model call and no embedding: the same input always gives the same
answer, so a reused verdict is reproducible.
"""

import re
import unicodedata
from dataclasses import dataclass

from agora.verification.models import ClaimKind

SIMILARITY = 0.75
MIN_TOKENS = 4
_STEM = 5
_WORD = re.compile(r'\d+(?:[.,]\d+)?|[^\W\d_]+')
_STOPWORDS = frozenset(
  {
    'a',
    'al',
    'ante',
    'como',
    'con',
    'cual',
    'de',
    'del',
    'desde',
    'e',
    'el',
    'ella',
    'ellos',
    'en',
    'entre',
    'es',
    'esa',
    'ese',
    'esta',
    'este',
    'esto',
    'ha',
    'han',
    'hasta',
    'la',
    'las',
    'le',
    'les',
    'lo',
    'los',
    'mas',
    'ni',
    'o',
    'para',
    'pero',
    'por',
    'que',
    'se',
    'ser',
    'si',
    'sobre',
    'su',
    'sus',
    'tambien',
    'u',
    'un',
    'una',
    'uno',
    'unos',
    'unas',
    'y',
    'ya',
    'muy',
    'segun',
    'cada',
    'todo',
    'toda',
    'todos',
    'todas',
    'otro',
    'otra',
    'otros',
    'otras',
  }
)
_NEGATIONS = frozenset(
  {
    'no',
    'nunca',
    'jamas',
    'ningun',
    'ninguna',
    'ninguno',
    'nadie',
    'nada',
    'tampoco',
  }
)
_STANCES = (
  'recha',
  'opone',
  'opon',
  'opuso',
  'elimi',
  'supri',
  'derog',
  'retir',
  'prohi',
  'impid',
  'imped',
  'frena',
  # Direction of change: `aumentar X` and `reducir X` are opposite
  # propositions even when every other word coincides.
  'aumen',
  'incre',
  'subir',
  'subio',
  'sube',
  'suben',
  'subid',
  'eleva',
  'reduc',
  'baj',
  'dismi',
  'recor',
  'crec',
  'cae',
  'caen',
  'cayo',
  'desce',
  'mejor',
  'empeo',
  'ampli',
  'limit',
  'congel',
)
_YEAR = re.compile(r'(?:19|20)\d\d')


@dataclass(frozen=True)
class ClaimTokens:
  """Comparable form of a claim's text."""

  stems: frozenset[str]
  numbers: frozenset[str]
  negations: frozenset[str]
  stances: frozenset[str]


def claim_tokens(text: str) -> ClaimTokens:
  folded = unicodedata.normalize('NFKD', text.casefold())
  plain = ''.join(c for c in folded if not unicodedata.combining(c))
  stems: set[str] = set()
  numbers: set[str] = set()
  negations: set[str] = set()
  stances: set[str] = set()
  for word in _WORD.findall(plain):
    if word[0].isdigit():
      numbers.add(word.replace(',', '.'))
    elif word in _NEGATIONS:
      negations.add(word)
    elif word not in _STOPWORDS:
      stem = word[:_STEM]
      stems.add(stem)
      stances.update(s for s in _STANCES if stem.startswith(s))
  return ClaimTokens(
    frozenset(stems),
    frozenset(numbers),
    frozenset(negations),
    frozenset(stances),
  )


def equivalent(a: str, b: str, kind: ClaimKind) -> bool:
  """Whether claims `a` and `b` (of `kind`) state the same proposition."""
  return tokens_equivalent(claim_tokens(a), claim_tokens(b), kind)


def tokens_equivalent(a: ClaimTokens, b: ClaimTokens, kind: ClaimKind) -> bool:
  if a.negations != b.negations or a.stances != b.stances:
    return False
  if kind is ClaimKind.PARTY_POSITION:
    # Only a year (`el programa de 2026`) may be omitted; a quantity
    # (`50.000 viviendas`) is part of what must be verified.
    if any(not _YEAR.fullmatch(n) for n in a.numbers ^ b.numbers):
      return False
  elif a.numbers != b.numbers:
    return False
  if not a.stems or not b.stems:
    return False
  if min(len(a.stems), len(b.stems)) < MIN_TOKENS:
    return a.stems == b.stems
  return len(a.stems & b.stems) / len(a.stems | b.stems) >= SIMILARITY
