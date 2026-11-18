"""`@ACRONYM` mention parsing for completed interventions."""

import re
from collections.abc import Sequence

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
