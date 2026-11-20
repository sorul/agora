"""Repetition effects on the pure coordinator: a flagged party loses
balance tie-breaks, a circular exchange ends the pair's challenge-driven
priority and `repetition` is an ambiguity value signal."""

from agora.orchestration.coordinator import (
  CoordinatorState,
  ParticipantRef,
  PendingChallenge,
  SignalContext,
  SpeakerSelected,
  apply_repetition,
  detect_ambiguity,
  explain,
  record_turn,
  start_round,
)


def state(**update: object) -> CoordinatorState:
  base = CoordinatorState(
    participants=tuple(
      ParticipantRef(party_id=a.lower(), acronym=a) for a in ('AA', 'BB', 'CC')
    ),
    round_number=2,
    max_interventions_per_round=9,
    challenge_tracking=True,
  )
  return base.model_copy(update=update)


def test_a_flagged_party_loses_balance_tie_breaks() -> None:
  s = record_turn(state(), 'cc', ())
  assert explain(s).decision == SpeakerSelected(party_id='aa', reason='balance')

  flagged = apply_repetition(s, 'aa', flagged=True)

  assert flagged.repetition_flagged == ('aa',)
  assert explain(flagged).decision == SpeakerSelected(
    party_id='bb', reason='balance'
  )


def test_the_flag_only_breaks_ties_on_turns() -> None:
  # `bb` already spoke this round: fewest turns still wins first.
  s = record_turn(record_turn(state(), 'bb', ()), 'cc', ())
  flagged = apply_repetition(s, 'aa', flagged=True)

  assert explain(flagged).decision == SpeakerSelected(
    party_id='aa', reason='balance'
  )


def test_the_next_turn_clears_the_flag() -> None:
  s = apply_repetition(state(), 'aa', flagged=True)

  after = record_turn(s, 'aa', ())
  unflagged = apply_repetition(s, 'aa', flagged=False)

  assert after.repetition_flagged == ()
  assert unflagged.repetition_flagged == ()


def test_a_circular_exchange_ends_the_pair_priority() -> None:
  owed = PendingChallenge(id=1, source='aa', target='bb', round_number=2)
  s = record_turn(state(challenges=(owed,)), 'aa', ('bb',))
  assert explain(s).decision == SpeakerSelected(
    party_id='bb', reason='pending_reply'
  )

  circular = apply_repetition(s, 'aa', flagged=True, circular_with=('bb',))

  assert circular.circular_pairs == (('aa', 'bb'),)
  assert circular.pair_capped('bb', 'aa')
  assert circular.owed_challenges() == ()
  assert explain(circular).rule == 'balance'


def test_circular_pairs_last_for_the_round() -> None:
  s = apply_repetition(state(), 'bb', flagged=True, circular_with=('aa',))

  later = start_round(s, 3)

  assert later.circular_pairs == ()
  assert later.repetition_flagged == ('bb',)


def test_a_flagged_candidate_is_a_value_signal() -> None:
  s = record_turn(state(), 'aa', ())
  assert detect_ambiguity(s, explain(s), SignalContext()) is None

  flagged = apply_repetition(s, 'aa', flagged=True)
  ambiguity = detect_ambiguity(flagged, explain(flagged), SignalContext())

  assert ambiguity is not None
  assert ambiguity.signals == ('repetition',)
  assert ambiguity.candidates == ('bb', 'cc')


def test_checkpoints_without_repetition_fields_load() -> None:
  data = state().model_dump(mode='json')
  del data['repetition_flagged'], data['circular_pairs']

  loaded = CoordinatorState.model_validate(data)

  assert loaded.repetition_flagged == () and loaded.circular_pairs == ()
