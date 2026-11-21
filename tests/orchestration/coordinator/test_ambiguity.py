"""Ambiguity detection: only a balance tie between guarded candidates
with a value signal is ambiguous; every other decision stays purely
deterministic."""

from agora.orchestration.coordinator import (
  CoordinatorState,
  EndRound,
  ParticipantRef,
  PendingChallenge,
  SignalContext,
  SpeakerSelected,
  detect_ambiguity,
  explain,
  may_be_ambiguous,
  record_turn,
  start_round,
  tied_candidates,
)

NO_SIGNALS = SignalContext()


def state(
  *, round_number: int = 2, max_per_round: int = 9, **update: object
) -> CoordinatorState:
  base = CoordinatorState(
    participants=tuple(
      ParticipantRef(party_id=a.lower(), acronym=a) for a in ('AA', 'BB', 'CC')
    ),
    round_number=round_number,
    max_interventions_per_round=max_per_round,
    challenge_tracking=True,
  )
  return base.model_copy(update=update)


def test_explain_reports_the_rule_and_the_deferred_ones() -> None:
  s = record_turn(state(), 'aa', ())

  explanation = explain(s)

  assert explanation.decision == SpeakerSelected(
    party_id='bb', reason='balance'
  )
  assert explanation.rule == 'balance'
  assert explanation.deferred == (
    'moderator_priority',
    'pending_reply',
    'reply_request',
    'opening',
  )
  assert explanation.eligible == ('aa', 'bb', 'cc')


def test_a_party_turn_alone_is_not_a_value_signal() -> None:
  s = record_turn(state(), 'aa', ())

  # A real tie, but "someone already spoke" adds no semantic value.
  assert may_be_ambiguous(s, explain(s))
  assert detect_ambiguity(s, explain(s), NO_SIGNALS) is None


def test_a_tie_with_a_value_signal_is_ambiguous() -> None:
  s = record_turn(state(), 'aa', ())

  ambiguity = detect_ambiguity(
    s, explain(s), SignalContext(answered_challenges=1)
  )

  assert ambiguity is not None
  # Tied on turns this round; order and recency are not applied.
  assert ambiguity.candidates == ('bb', 'cc')
  assert ambiguity.signals == ('answered_challenge',)
  assert ambiguity.fallback == SpeakerSelected(party_id='bb', reason='balance')


def test_the_first_turn_of_a_round_needs_another_signal() -> None:
  s = state()

  assert may_be_ambiguous(s, explain(s))
  assert detect_ambiguity(s, explain(s), NO_SIGNALS) is None
  signals = SignalContext(topic_changed=True, open_contradictions=1)
  ambiguity = detect_ambiguity(s, explain(s), signals)
  assert ambiguity is not None
  assert ambiguity.candidates == ('aa', 'bb', 'cc')
  assert ambiguity.signals == ('open_contradiction', 'topic_changed')
  answered = SignalContext(answered_challenges=2)
  found = detect_ambiguity(s, explain(s), answered)
  assert found is not None and found.signals == ('answered_challenge',)


def test_a_single_candidate_is_never_ambiguous() -> None:
  s = record_turn(record_turn(state(), 'aa', ()), 'bb', ())

  assert tied_candidates(s) == ('cc',)
  assert detect_ambiguity(s, explain(s), NO_SIGNALS) is None


def test_a_deterministic_rule_choice_is_never_ambiguous() -> None:
  s = record_turn(state(), 'aa', ())
  owed = s.model_copy(
    update={
      'challenges': (
        PendingChallenge(id=1, source='aa', target='cc', round_number=2),
      )
    }
  )
  directed = s.model_copy(update={'moderator_directive': 'cc'})

  for case in (owed, directed):
    explanation = explain(case)
    assert explanation.rule in {'pending_reply', 'moderator_priority'}
    assert not may_be_ambiguous(case, explanation)
    assert detect_ambiguity(case, explanation, NO_SIGNALS) is None


def test_round_one_openings_are_never_ambiguous() -> None:
  s = record_turn(state(round_number=1), 'aa', ())

  explanation = explain(s)

  assert explanation.rule == 'opening'
  assert detect_ambiguity(s, explanation, NO_SIGNALS) is None


def test_an_ended_round_is_never_ambiguous() -> None:
  # Everyone spoke and nothing is owed: the round ends deterministically.
  s = state()
  for party in ('aa', 'bb', 'cc'):
    s = record_turn(s, party, ())
  explanation = explain(s)
  assert explanation.decision == EndRound(reason='all_spoke')
  assert explanation.rule is None
  assert detect_ambiguity(s, explanation, NO_SIGNALS) is None

  def no_rule(_: CoordinatorState) -> None:
    return None

  class Never:
    name = 'never'
    decide = staticmethod(no_rule)

  first = state()
  ended = explain(first, rules=[Never()])
  assert ended.decision == EndRound(reason='no_rule_matched')
  assert ended.deferred == ('never',)
  assert detect_ambiguity(first, ended, SignalContext(topic_changed=True)) is (
    None
  )


def test_a_capped_pair_exchange_is_not_offered() -> None:
  s = record_turn(state(), 'aa', ())
  s = s.model_copy(update={'exchange_pair': ('aa', 'bb'), 'exchange_count': 2})

  assert tied_candidates(s) == ('cc',)
  assert detect_ambiguity(s, explain(s), NO_SIGNALS) is None


def test_ineligible_and_consecutive_speakers_are_not_offered() -> None:
  # Cap: ceil(3 / 3) + 1 = 2 turns per party in a 3-turn round.
  s = state(max_per_round=3)
  s = record_turn(record_turn(s, 'aa', ()), 'bb', ())
  s = record_turn(s, 'aa', ())
  assert not s.is_eligible('aa')
  assert tied_candidates(s) == ('cc',)

  t = record_turn(record_turn(state(), 'aa', ()), 'bb', ())
  t = record_turn(record_turn(t, 'cc', ()), 'aa', ())
  # bb and cc tie on one turn; aa has two and spoke last.
  assert tied_candidates(t) == ('bb', 'cc')


def test_a_new_round_resets_the_llm_call_count() -> None:
  s = state().model_copy(update={'llm_calls': 2})

  assert start_round(s, 3).llm_calls == 0
  assert record_turn(s, 'aa', ()).llm_calls == 2
