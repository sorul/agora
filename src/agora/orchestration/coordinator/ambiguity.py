"""Real ambiguity between valid candidates: pure, deterministic and
explainable.

The hybrid coordinator may ask an LLM to break a tie only when this
module reports one (see `orchestration.hybrid_coordinator`). A turn is
ambiguous when, and only when:

1. the balance rule chose the speaker: every earlier rule (moderator
   priority, pending challenges, reply requests, openings) deferred. An
   ended round (`no_rule_matched`, `no_eligible_speaker`, ...) is never
   ambiguous: it keeps ending deterministically;
2. two or more candidates tie on the balance criterion (turns this
   round). Order and recency, the balance rule's own tiebreaks, are not
   applied before asking. Candidates are the participants that pass
   every guard: under the per-agent cap, not a consecutive turn, and
   not continuing an exchange with the last speaker that already reached
   `max_pair_exchanges`;
3. at least one value signal says a semantic choice can matter:

   - `answered_challenge`: a challenge was answered this round, a
     natural rebuttal opportunity;
   - `open_contradiction`: the debate has contradicted claims not yet
     corrected, which another party may rebut;
   - `topic_changed`: the moderator changed the topic after the last
     party turn;
   - `repetition`: a candidate or the last speaker was flagged for
     repetition in its last turn (`orchestration.repetition`), so
     choosing who can redirect the debate matters.

   "A party already spoke this round" is deliberately not a signal: it
   holds at almost every turn, so it would ask the LLM nearly every
   round instead of only when a semantic choice adds value.

The signals that need storage (`SignalContext`) are gathered by the
caller only when 1 and 2 hold (`may_be_ambiguous`).
"""

from dataclasses import dataclass
from typing import Literal

from agora.orchestration.coordinator.coordinator import Explanation
from agora.orchestration.coordinator.rules import balance_order
from agora.orchestration.coordinator.state import (
  CoordinatorState,
  SpeakerSelected,
)

AmbiguitySignal = Literal[
  'answered_challenge', 'open_contradiction', 'topic_changed', 'repetition'
]


@dataclass(frozen=True)
class SignalContext:
  """Value signals read from storage: challenges answered this round,
  contradicted claims of the debate still open, and whether the topic
  changed after the last party turn."""

  answered_challenges: int = 0
  open_contradictions: int = 0
  topic_changed: bool = False


@dataclass(frozen=True)
class Ambiguity:
  """A real tie: `candidates` (party ids, in the deterministic balance
  order, which presentation keeps but the LLM is told carries no
  preference), the `signals` that make a semantic choice worthwhile and
  the deterministic `fallback` (the balance rule's own choice)."""

  candidates: tuple[str, ...]
  signals: tuple[AmbiguitySignal, ...]
  fallback: SpeakerSelected


def tied_candidates(state: CoordinatorState) -> tuple[str, ...]:
  """The candidates that pass every guard and tie on the fewest turns
  this round, in the balance order."""
  last = state.last_speaker
  guarded = [
    p
    for p in balance_order(state)
    if last is None or not state.pair_capped(p, last)
  ]
  if not guarded:
    return ()
  fewest = min(state.count(p) for p in guarded)
  return tuple(p for p in guarded if state.count(p) == fewest)


def may_be_ambiguous(state: CoordinatorState, explanation: Explanation) -> bool:
  """Conditions 1 and 2 (see the module doc): worth gathering signals."""
  return (
    explanation.rule == 'balance'
    and isinstance(explanation.decision, SpeakerSelected)
    and len(tied_candidates(state)) >= 2
  )


def ambiguity_signals(
  state: CoordinatorState, context: SignalContext
) -> tuple[AmbiguitySignal, ...]:
  """The value signals present, in a fixed order."""
  signals: list[AmbiguitySignal] = []
  if context.answered_challenges > 0:
    signals.append('answered_challenge')
  if context.open_contradictions > 0:
    signals.append('open_contradiction')
  if context.topic_changed:
    signals.append('topic_changed')
  involved = {*tied_candidates(state), state.last_speaker}
  if involved & set(state.repetition_flagged):
    signals.append('repetition')
  return tuple(signals)


def detect_ambiguity(
  state: CoordinatorState,
  explanation: Explanation,
  context: SignalContext,
) -> Ambiguity | None:
  """The tie the LLM may break, or `None` (see the module doc)."""
  decision = explanation.decision
  if not may_be_ambiguous(state, explanation):
    return None
  assert isinstance(decision, SpeakerSelected)
  signals = ambiguity_signals(state, context)
  if not signals:
    return None
  return Ambiguity(
    candidates=tied_candidates(state), signals=signals, fallback=decision
  )
