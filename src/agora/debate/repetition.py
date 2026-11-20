"""Repetition and circularity flags of party interventions.

A flag is a diagnostic about a turn already published: it never alters
its text and never triggers a regeneration. It only influences later
decisions (coordinator tie-breaks, the challenge-driven priority of a
pair, the flagged party's next prompt). See `orchestration.repetition`
for the detection rules and exemptions.

Kinds:

- `exact`: the same normalized text as an earlier turn of the party;
- `near_duplicate`: word 3-gram Jaccard or local embedding cosine with
  an earlier turn of the party at or above its threshold;
- `circular_exchange`: two parties repeat the same back-and-forth (each
  one's turn repeats its previous turn of the exchange);
- `repeated_challenge`: a challenge equivalent to one the target
  already answered, from the same source; the new challenge is stored
  `dropped` with reason `repeated_answered`.

`after_topic_change`: the compared turn precedes the latest topic
change (the party brings an old argument back on a new topic).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agora.shared.types import NonEmptyStr, UtcDatetime, utc_now

RepetitionKind = Literal[
  'exact', 'near_duplicate', 'circular_exchange', 'repeated_challenge'
]
REPETITION_KINDS: tuple[RepetitionKind, ...] = (
  'exact',
  'near_duplicate',
  'circular_exchange',
  'repeated_challenge',
)

# Reason of a challenge dropped because it repeats an answered one.
REPEATED_ANSWERED_REASON = 'repeated_answered'


class RepetitionFlag(BaseModel):
  """One flag; `id` is `None` until it is stored. Scores are `None`
  when the signal was not computed (no embedder, exact match)."""

  model_config = ConfigDict(frozen=True)

  id: int | None = None
  debate_id: NonEmptyStr
  intervention_id: NonEmptyStr
  speaker_id: NonEmptyStr
  kind: RepetitionKind
  ngram_score: float | None = Field(default=None, ge=0, le=1)
  embedding_score: float | None = Field(default=None, ge=-1, le=1)
  compared_intervention_id: str | None = None
  # The other party of a circular exchange or a repeated challenge.
  counterpart_id: str | None = None
  challenge_id: int | None = None
  after_topic_change: bool = False
  reason: NonEmptyStr
  created_at: UtcDatetime = Field(default_factory=utc_now)
