"""Challenge-aware rule chain: moderator → pending challenges → reply
requests → opening → balance, with anti-loop and anti-monopoly guards."""

from agora.orchestration.coordinator import (
  CoordinatorState,
  EndRound,
  ParticipantRef,
  PendingChallenge,
  SpeakerSelected,
  decide,
  record_turn,
  start_round,
)


def state(
  *,
  round_number: int = 2,
  max_per_round: int = 9,
  challenges: tuple[PendingChallenge, ...] = (),
  **update: object,
) -> CoordinatorState:
  base = CoordinatorState(
    participants=tuple(
      ParticipantRef(party_id=a.lower(), acronym=a) for a in ('AA', 'BB', 'CC')
    ),
    round_number=round_number,
    max_interventions_per_round=max_per_round,
    challenges=challenges,
    challenge_tracking=True,
  )
  return base.model_copy(update=update)


def challenge(
  id: int, source: str, target: str, kind: str = 'challenge'
) -> PendingChallenge:
  return PendingChallenge.model_validate(
    {'id': id, 'source': source, 'target': target, 'kind': kind}
  )


def chosen(s: CoordinatorState) -> tuple[str, str]:
  decision = decide(s)
  assert isinstance(decision, SpeakerSelected)
  return decision.party_id, decision.reason


def test_the_oldest_pending_challenge_target_speaks_next() -> None:
  s = record_turn(state(), 'aa', ())
  s = s.model_copy(
    update={'challenges': (challenge(7, 'aa', 'cc'), challenge(3, 'aa', 'bb'))}
  )

  assert chosen(s) == ('bb', 'pending_reply')


def test_moderator_priority_wins_over_challenges() -> None:
  s = state(challenges=(challenge(1, 'aa', 'bb'),), moderator_directive='cc')

  assert chosen(s) == ('cc', 'moderator_priority')


def test_a_challenge_never_gives_a_consecutive_turn() -> None:
  s = record_turn(state(), 'bb', ())
  s = s.model_copy(update={'challenges': (challenge(1, 'aa', 'bb'),)})

  assert chosen(s) == ('aa', 'balance')


def test_the_per_agent_cap_applies_to_challenges() -> None:
  # Cap: ceil(3 / 3) + 1 = 2 turns per round.
  s = state(max_per_round=3)
  for speaker in ('bb', 'aa', 'bb'):
    s = record_turn(s, speaker, ())
  s = s.model_copy(update={'challenges': (challenge(1, 'aa', 'bb'),)})

  assert not s.is_eligible('bb')
  assert decide(s) == EndRound(reason='max_interventions')


def test_a_circular_exchange_is_capped_then_defers_to_balance() -> None:
  s = state(max_per_round=20)
  s = record_turn(s, 'aa', ('bb',))  # AA challenges BB.
  s = record_turn(s, 'bb', ('aa',), exchange_with='aa')  # BB answers.
  s = record_turn(s, 'aa', ('bb',), exchange_with='bb')  # AA answers.
  s = s.model_copy(update={'challenges': (challenge(9, 'aa', 'bb'),)})

  assert s.exchange_pair == ('aa', 'bb') and s.exchange_count == 2
  assert chosen(s) == ('cc', 'balance')

  s = record_turn(s, 'cc', ())
  assert s.exchange_count == 0
  assert chosen(s) == ('bb', 'pending_reply')


def test_a_reply_request_gives_the_requester_the_floor_once_per_round() -> None:
  s = state(max_per_round=20)
  s = record_turn(s, 'aa', ())
  s = record_turn(s, 'bb', ('cc',))
  s = s.model_copy(
    update={'challenges': (challenge(4, 'cc', 'bb', 'reply_request'),)}
  )

  # CC has fewer turns than the average (0 < 2 / 3).
  assert chosen(s) == ('cc', 'reply_request')

  s = record_turn(s, 'cc', (), used_reply_request=True)
  s = record_turn(s, 'aa', ())
  # A repeated request in the same round grants nothing.
  s = s.model_copy(
    update={'challenges': (challenge(5, 'cc', 'bb', 'reply_request'),)}
  )
  assert 'cc' in s.reply_requests_used
  assert s.honorable_reply_requests() == ()
  assert decide(s) == EndRound(reason='all_spoke')

  # A new round makes it honorable again.
  s = start_round(s, 3)
  s = record_turn(s, 'aa', ('cc',))
  assert chosen(s) == ('cc', 'reply_request')


def test_a_reply_request_needs_a_challenge_or_fewer_turns() -> None:
  s = state(max_per_round=20)
  for speaker in ('aa', 'bb', 'cc', 'aa'):
    s = record_turn(s, speaker, ())
  # AA has more turns than the average and nobody challenged it.
  s = s.model_copy(
    update={'challenges': (challenge(1, 'aa', 'bb', 'reply_request'),)}
  )

  assert s.honorable_reply_requests() == ()
  assert decide(s) == EndRound(reason='all_spoke')

  targeted = s.model_copy(
    update={
      'challenges': (
        challenge(1, 'aa', 'bb', 'reply_request'),
        challenge(2, 'cc', 'aa'),
      )
    }
  )
  assert targeted.honorable_reply_requests() != ()


def test_a_pending_challenge_keeps_the_round_open() -> None:
  s = state()
  for speaker in ('aa', 'bb', 'cc'):
    s = record_turn(s, speaker, ())

  assert decide(s) == EndRound(reason='all_spoke')
  owed = s.model_copy(update={'challenges': (challenge(1, 'cc', 'aa'),)})
  assert chosen(owed) == ('aa', 'pending_reply')


def test_without_tracking_the_phase1_pending_replies_apply() -> None:
  s = state(challenges=(challenge(1, 'aa', 'cc'),), challenge_tracking=False)
  s = record_turn(s, 'aa', ('bb',))

  assert chosen(s) == ('bb', 'pending_reply')


def test_a_checkpoint_from_before_phase5_still_loads() -> None:
  old = {
    'participants': [
      {'party_id': 'aa', 'acronym': 'AA'},
      {'party_id': 'bb', 'acronym': 'BB'},
    ],
    'round_number': 2,
    'max_interventions_per_round': 4,
    'interventions': [{'speaker': 'aa', 'addressed_to': ['bb']}],
    'pending_replies': [{'party_id': 'bb', 'requested_by': 'aa'}],
    'last_speaker': 'aa',
    'turn_counter': 5,
    'last_spoken_turn': {'aa': 5},
    'moderator_directive': None,
  }

  loaded = CoordinatorState.model_validate(old)

  assert loaded.challenges == () and not loaded.challenge_tracking
  assert loaded.exchange_count == 0 and loaded.reply_requests_used == ()
  assert chosen(loaded) == ('bb', 'pending_reply')
