"""`@ACRONYM` mention parsing for completed interventions.

`classify_mentions` gives every valid mention a deterministic intent
from the sentence it appears in (no LLM call, nothing hidden in the
visible text), in this precedence:

1. `reply_request`: the speaker asks for the floor (`pido la palabra`,
   `solicito réplica`, `quiero replicar`, `turno de réplica`…).
2. `clarification`: it asks the target to clarify or specify
   (`aclare`, `aclárenos`, `precise`, `explique`, `explicar`…).
3. `question`: the sentence ends with `?` or contains `¿`.
4. `challenge`: anything else (a rebuttal), the default.

Matching ignores case and accents. A party mentioned several times
takes the intent of its first mention. Mentions of an unknown acronym
or of the speaker itself are reported as invalid (never addressed).
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from agora.debate.challenges import ChallengeKind
from agora.orchestration.coordinator.state import ParticipantRef

# A mention is `@` + a party handle (an uppercase letter, then 1-9
# uppercase letters or digits), not glued to a preceding word (so
# e-mail-like text is ignored) nor followed by more word characters, so
# `@PP` never matches inside `@PPX` and `@D21` never inside `@D21x`.
_MENTION = re.compile(r'(?<![\w@])@([A-Z][A-Z0-9]{1,9})(?!\w)')


def parse_mentions(
  text: str, participants: Sequence[ParticipantRef], speaker_id: str
) -> tuple[str, ...]:
  """Party ids addressed in `text`, in order of first appearance.

  Matching is case-sensitive against participant acronyms; the speaker,
  unknown acronyms and repeats are ignored.
  """
  by_acronym = {p.acronym: p.party_id for p in participants}
  addressed: list[str] = []
  for acronym in _MENTION.findall(text):
    party_id = by_acronym.get(acronym)
    if party_id is None or party_id == speaker_id or party_id in addressed:
      continue
    addressed.append(party_id)
  return tuple(addressed)


_SENTENCE_END = re.compile(r'[.!?…\n]')
_REPLY_CUES = re.compile(
  r'\b(pido la palabra|solicito (la )?replica|pido (la )?replica'
  r'|quiero replicar|turno de replica|derecho (a|de) replica)\b'
)
_CLARIFY_CUES = re.compile(
  r'\b(aclar\w*|precis(e|en|enos|eme)|expliqu\w*|explicar\w*)\b'
)


@dataclass(frozen=True)
class MentionIntent:
  party_id: str
  acronym: str
  kind: ChallengeKind


@dataclass(frozen=True)
class InvalidMention:
  acronym: str
  reason: Literal['unknown', 'self']


@dataclass(frozen=True)
class MentionScan:
  intents: tuple[MentionIntent, ...]
  invalid: tuple[InvalidMention, ...]

  @property
  def addressed(self) -> tuple[str, ...]:
    return tuple(i.party_id for i in self.intents)


def classify_mentions(
  text: str, participants: Sequence[ParticipantRef], speaker_id: str
) -> MentionScan:
  """The intent of every valid mention, in order of first appearance
  (the same parties as `parse_mentions`), and the invalid ones."""
  by_acronym = {p.acronym: p.party_id for p in participants}
  intents: list[MentionIntent] = []
  invalid: list[InvalidMention] = []
  seen: set[str] = set()
  for match in _MENTION.finditer(text):
    acronym = match.group(1)
    party_id = by_acronym.get(acronym)
    if party_id is None or party_id == speaker_id:
      reason: Literal['unknown', 'self'] = (
        'unknown' if party_id is None else 'self'
      )
      if all(i.acronym != acronym for i in invalid):
        invalid.append(InvalidMention(acronym=acronym, reason=reason))
      continue
    if party_id in seen:
      continue
    seen.add(party_id)
    kind = classify_sentence(_sentence_at(text, match.start()))
    intents.append(MentionIntent(party_id, acronym, kind))
  return MentionScan(tuple(intents), tuple(invalid))


def classify_sentence(sentence: str) -> ChallengeKind:
  """The intent of a sentence that mentions a party (see the module)."""
  plain = _plain(sentence)
  if _REPLY_CUES.search(plain):
    return 'reply_request'
  if _CLARIFY_CUES.search(plain):
    return 'clarification'
  if plain.rstrip().endswith('?') or '¿' in plain:
    return 'question'
  return 'challenge'


def _sentence_at(text: str, position: int) -> str:
  """The sentence around `position`, its closing punctuation included."""
  start = 0
  for end in _SENTENCE_END.finditer(text, 0, position):
    start = end.end()
  closing = _SENTENCE_END.search(text, position)
  stop = len(text) if closing is None else closing.end()
  return text[start:stop]


def _plain(text: str) -> str:
  decomposed = unicodedata.normalize('NFD', text.lower())
  return ''.join(c for c in decomposed if not unicodedata.combining(c))
