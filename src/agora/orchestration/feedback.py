"""Bounded selection of cumulative fact-check feedback for one speaker.

The candidates are the `contradicted` and `insufficient_evidence` claims
of every earlier round whose verification is `completed` (see
`VerificationRepository.list_feedback_candidates`). `select_feedback`
keeps at most `FEEDBACK_MAX_ITEMS`, in this priority:

1. the speaker's own unresolved contradictions: `open` first, then
   `acknowledged` (acknowledged but not rectified yet);
2. other participants' contradictions relevant to the current topic:
   deterministic lexical overlap between the claim and the debate
   question plus the most recent interventions, highest overlap first;
3. the other participants' remaining contradictions, most recent first;
4. the speaker's own `insufficient_evidence` claims of the last
   `RECENT_INSUFFICIENT_ROUNDS` rounds, most recent first (they are
   neither confirmation nor refutation and never resolvable).

`corrected` claims are never selected. Duplicates (same claim id or same
normalized claim text) keep the first, higher-priority entry. Ties keep
storage order (round, then extraction order), so the selection is
stable. The rendered section has its own character cap (see
`agora.orchestration.prompts`).
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence

from agora.debate.models import Intervention
from agora.verification.models import (
  ClaimResolution,
  VerificationStatus,
  VerifiedClaim,
)

FEEDBACK_MAX_ITEMS = 8
RECENT_INSUFFICIENT_ROUNDS = 2
TOPIC_RECENT_INTERVENTIONS = 3
_MIN_TOKEN_CHARS = 4
_WORD = re.compile(r'\w+')
_STOPWORDS = frozenset(
  {
    'como',
    'cada',
    'cual',
    'cuando',
    'desde',
    'donde',
    'entre',
    'esta',
    'este',
    'esto',
    'estos',
    'estas',
    'hacia',
    'hasta',
    'mas',
    'mismo',
    'muchos',
    'para',
    'pero',
    'porque',
    'puede',
    'segun',
    'sido',
    'sobre',
    'solo',
    'tambien',
    'tiene',
    'todo',
    'todos',
    'unos',
    'unas',
    'usted',
  }
)


def tokens(text: str) -> frozenset[str]:
  """Case- and accent-insensitive content words of `text`."""
  folded = unicodedata.normalize('NFKD', text.casefold())
  plain = ''.join(ch for ch in folded if not unicodedata.combining(ch))
  return frozenset(
    word
    for word in _WORD.findall(plain)
    if len(word) >= _MIN_TOKEN_CHARS
    and word not in _STOPWORDS
    and not word.isdigit()
  )


def topic_tokens(
  question: str, recent: Sequence[Intervention]
) -> frozenset[str]:
  """Words of the question and the last few interventions."""
  texts = [question, *(i.content for i in recent[-TOPIC_RECENT_INTERVENTIONS:])]
  return frozenset().union(*(tokens(t) for t in texts))


def _normalized(item: VerifiedClaim) -> str:
  return ' '.join(item.claim.text.casefold().split())


def _status(item: VerifiedClaim) -> VerificationStatus | None:
  return None if item.verdict is None else item.verdict.status


def select_feedback(
  candidates: Iterable[VerifiedClaim],
  *,
  speaker_id: str,
  round_number: int,
  topic: frozenset[str] = frozenset(),
  max_items: int = FEEDBACK_MAX_ITEMS,
) -> list[VerifiedClaim]:
  """The prioritized, deduplicated and bounded findings for `speaker_id`
  in round `round_number` (see the module docstring)."""
  pool = [
    c
    for c in candidates
    if c.claim.round_number < round_number
    and c.resolution is not ClaimResolution.CORRECTED
  ]
  contradicted = [
    c for c in pool if _status(c) is VerificationStatus.CONTRADICTED
  ]
  own = [c for c in contradicted if c.claim.speaker_id == speaker_id]
  own.sort(key=lambda c: c.resolution is ClaimResolution.ACKNOWLEDGED)
  others = [c for c in contradicted if c.claim.speaker_id != speaker_id]
  newest_first = sorted(others, key=lambda c: -c.claim.round_number)
  scored = [(len(tokens(c.claim.text) & topic), c) for c in newest_first]
  relevant = [
    c for _, c in sorted((s for s in scored if s[0] > 0), key=lambda s: -s[0])
  ]
  insufficient = sorted(
    (
      c
      for c in pool
      if c.claim.speaker_id == speaker_id
      and _status(c) is VerificationStatus.INSUFFICIENT_EVIDENCE
      and c.claim.round_number >= round_number - RECENT_INSUFFICIENT_ROUNDS
    ),
    key=lambda c: -c.claim.round_number,
  )
  selected: list[VerifiedClaim] = []
  seen_ids: set[str] = set()
  seen_texts: set[str] = set()
  for item in (*own, *relevant, *newest_first, *insufficient):
    text = _normalized(item)
    if item.claim.id in seen_ids or text in seen_texts:
      continue
    seen_ids.add(item.claim.id)
    seen_texts.add(text)
    selected.append(item)
    if len(selected) >= max_items:
      break
  return selected
