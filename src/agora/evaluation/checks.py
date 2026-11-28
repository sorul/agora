"""Deterministic per-turn and per-debate quality checks.

Every metric is computed from the published text and the stored ledger,
so two runs over the same debate give the same report. Dimensions that
need human judgement (argumentative depth, documentary fidelity) are
reported as proxies and labelled as such in the report.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

# Phrases that turn a spokesperson into a documentary analyst. Matched
# accent- and case-insensitively; generic, not topic-specific.
ANALYST_PATTERNS: tuple[str, ...] = (
  r'no consta documentacion',
  r'en los fragmentos (aportados|disponibles)',
  r'\(version \d+\)',
  r'conviene analizar metodicamente',
  r'certezas documentales',
  r'en los textos (aportados|disponibles)',
  r'publicado el \d{1,2} de \w+ de \d{4}',
)
_ANALYST = [re.compile(p) for p in ANALYST_PATTERNS]
_HEADING = re.compile(r'^\s*(#{1,6}\s|\*\*\d+\.|\d+\.\s|\*\*[^*]+:\*\*)', re.M)
_BULLET = re.compile(r'^\s*[*\-•]\s', re.M)
_MARKER = re.compile(r'\[(?:F|W)\d+\]')
_EPISTEMIC = re.compile(r'\[(?:hipot[eé]tico|sin verificar)\]', re.I)
_WORD = re.compile(r'\w+')
_STOP = frozenset(
  {
    'a',
    'al',
    'algo',
    'como',
    'con',
    'de',
    'del',
    'el',
    'en',
    'es',
    'esa',
    'ese',
    'esta',
    'este',
    'la',
    'las',
    'lo',
    'los',
    'mas',
    'me',
    'mi',
    'muy',
    'no',
    'nos',
    'o',
    'para',
    'pero',
    'por',
    'que',
    'se',
    'si',
    'sin',
    'sobre',
    'su',
    'sus',
    'te',
    'tu',
    'un',
    'una',
    'uno',
    'y',
    'ya',
    'hay',
    'ha',
    'han',
    'son',
    'ser',
    'vuestra',
    'vuestro',
    'vuestras',
    'vuestros',
    'quiero',
    'saber',
    'opinion',
  }
)


def fold(text: str) -> str:
  """Lowercase without accents."""
  decomposed = unicodedata.normalize('NFKD', text.casefold())
  return ''.join(c for c in decomposed if not unicodedata.combining(c))


def content_words(text: str) -> set[str]:
  """Accent-folded content words (stop words and short tokens dropped)."""
  return {
    w
    for w in _WORD.findall(fold(_MARKER.sub(' ', text)))
    if len(w) > 3 and w not in _STOP and not w.isdigit()
  }


def _trigrams(text: str) -> set[tuple[str, ...]]:
  words = _WORD.findall(fold(_MARKER.sub(' ', _EPISTEMIC.sub(' ', text))))
  return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}


@dataclass(frozen=True)
class Turn:
  """One published intervention, as the evaluator sees it."""

  speaker: str
  content: str
  invalid_markers: int = 0
  cited: int = 0


@dataclass(frozen=True)
class TurnScore:
  """Deterministic checks of one turn."""

  speaker: str
  words: int
  analyst_phrases: int
  headings: int
  bullets: int
  markers: int
  epistemic_markers: int
  question_overlap: float
  novelty: float
  invalid_markers: int


@dataclass(frozen=True)
class CallStats:
  """Ledger of one debate: tokens and how each call ended."""

  calls: int = 0
  input_tokens: int = 0
  output_tokens: int = 0
  outcomes: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class DebateScore:
  """Aggregate of a debate's turns and ledger."""

  turns: tuple[TurnScore, ...]
  calls: CallStats

  @property
  def published(self) -> int:
    return len(self.turns)

  def mean(self, attr: str) -> float:
    if not self.turns:
      return 0.0
    return sum(float(getattr(t, attr)) for t in self.turns) / len(self.turns)

  def total(self, attr: str) -> int:
    return sum(int(getattr(t, attr)) for t in self.turns)

  @property
  def input_tokens_per_turn(self) -> float:
    return self.calls.input_tokens / self.published if self.turns else 0.0


def score_turn(
  turn: Turn, question: str, previous: Sequence[Turn]
) -> TurnScore:
  """Checks of `turn` against the moderator `question` and every earlier
  turn (novelty = share of its word trigrams never said before)."""
  folded = fold(turn.content)
  asked = content_words(question)
  said = content_words(turn.content)
  overlap = len(asked & said) / len(asked) if asked else 0.0
  own = _trigrams(turn.content)
  seen: set[tuple[str, ...]] = set()
  for earlier in previous:
    seen |= _trigrams(earlier.content)
  novelty = len(own - seen) / len(own) if own else 0.0
  return TurnScore(
    speaker=turn.speaker,
    words=len(_WORD.findall(turn.content)),
    analyst_phrases=sum(len(p.findall(folded)) for p in _ANALYST),
    headings=len(_HEADING.findall(turn.content)),
    bullets=len(_BULLET.findall(turn.content)),
    markers=len(_MARKER.findall(turn.content)),
    epistemic_markers=len(_EPISTEMIC.findall(turn.content)),
    question_overlap=round(overlap, 3),
    novelty=round(novelty, 3),
    invalid_markers=turn.invalid_markers,
  )


def score_debate(
  question: str, turns: Sequence[Turn], calls: CallStats
) -> DebateScore:
  """Score every turn in order."""
  scored = tuple(
    score_turn(t, question, turns[:n]) for n, t in enumerate(turns)
  )
  return DebateScore(turns=scored, calls=calls)
