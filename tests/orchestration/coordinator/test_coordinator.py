import math
import random
from itertools import pairwise

import pytest
from pydantic import ValidationError

from agora.orchestration.coordinator import (
  CoordinatorState,
  Decision,
  EndRound,
  ParticipantRef,
  SpeakerSelected,
  apply_intervention,
  decide,
  default_rules,
  per_agent_cap,
  start_round,
)


def participants(*acronyms: str) -> tuple[ParticipantRef, ...]:
  return tuple(ParticipantRef(party_id=a.lower(), acronym=a) for a in acronyms)


def new_state(
  *acronyms: str, round_number: int = 1, max_per_round: int = 10
) -> CoordinatorState:
  return CoordinatorState(
    participants=participants(*acronyms),
    round_number=round_number,
    max_interventions_per_round=max_per_round,
  )


def run_round(
  state: CoordinatorState,
  say: dict[str, list[str]] | None = None,
  *,
  limit: int = 100,
) -> tuple[list[tuple[str, str]], EndRound, CoordinatorState]:
  """Drive one round; `say[party]` is consumed as successive contents."""
  scripts = {k: list(v) for k, v in (say or {}).items()}
  turns: list[tuple[str, str]] = []
  for _ in range(limit):
    decision = decide(state)
    if isinstance(decision, EndRound):
      return turns, decision, state
    turns.append((decision.party_id, decision.reason))
    lines = scripts.get(decision.party_id) or ['']
    content = lines.pop(0) if len(lines) > 1 else lines[0]
    state = apply_intervention(state, decision.party_id, content)
  raise AssertionError('round did not terminate')


def speakers(turns: list[tuple[str, str]]) -> list[str]:
  return [speaker for speaker, _ in turns]


def test_round_one_gives_each_participant_one_opening_in_order() -> None:
  turns, end, _ = run_round(new_state('PFN', 'UFS', 'MFC'))

  assert turns == [
    ('pfn', 'opening'),
    ('ufs', 'opening'),
    ('mfc', 'opening'),
  ]
  assert end.reason == 'all_spoke'


def test_mention_gives_the_addressee_priority() -> None:
  turns, _, _ = run_round(
    new_state('PFN', 'UFS', 'MFC'), {'pfn': ['Pregunto a @MFC.']}
  )

  assert turns == [
    ('pfn', 'opening'),
    ('mfc', 'pending_reply'),
    ('ufs', 'opening'),
  ]


def test_real_handles_route_replies_within_the_debate() -> None:
  state = CoordinatorState(
    participants=(
      ParticipantRef(party_id='psoe', acronym='PSOE'),
      ParticipantRef(party_id='pp', acronym='PP'),
      ParticipantRef(party_id='democracia21', acronym='D21'),
    ),
    round_number=1,
    max_interventions_per_round=10,
  )

  turns, _, _ = run_round(
    state, {'psoe': ['Pregunto a @VOX y a @D21, y también a @SALF.']}
  )

  # VOX and SALF are not in this debate, so only D21 owes a reply.
  assert turns == [
    ('psoe', 'opening'),
    ('democracia21', 'pending_reply'),
    ('pp', 'opening'),
  ]


def test_oldest_pending_reply_goes_first() -> None:
  state = new_state('PFN', 'UFS', 'MFC', round_number=2)
  state = apply_intervention(state, 'pfn', '@UFS y @MFC, respondan.')

  first = decide(state)
  state = apply_intervention(state, 'ufs', '')
  second = decide(state)

  assert first == SpeakerSelected(party_id='ufs', reason='pending_reply')
  assert second == SpeakerSelected(party_id='mfc', reason='pending_reply')


def test_speaker_reply_clears_own_pending_and_dedupes() -> None:
  state = new_state('PFN', 'UFS', 'MFC', round_number=2)
  state = apply_intervention(state, 'pfn', '@UFS')
  state = apply_intervention(state, 'mfc', '@UFS otra vez')

  assert [p.party_id for p in state.pending_replies] == ['ufs']
  state = apply_intervention(state, 'ufs', 'Respondo.')
  assert state.pending_replies == ()


def test_no_consecutive_turns_when_alternatives_exist() -> None:
  state = new_state('PFN', 'UFS', 'MFC', round_number=2)
  # Last speaker of the previous round must not open this round.
  state = state.model_copy(update={'last_speaker': 'pfn'})

  turns, _, _ = run_round(state, {'ufs': ['@PFN'], 'pfn': ['@UFS']})

  order = speakers(turns)
  assert order[0] != 'pfn'
  assert all(a != b for a, b in pairwise(order))


def test_pending_reply_for_last_speaker_waits_for_alternative() -> None:
  state = new_state('PFN', 'UFS', 'MFC', round_number=2)
  state = apply_intervention(state, 'ufs', '@PFN')
  state = apply_intervention(state, 'pfn', '@UFS')
  assert decide(state) == SpeakerSelected(
    party_id='ufs', reason='pending_reply'
  )
  # Pretend ufs spoke last: its pending reply would now be consecutive.
  state = state.model_copy(update={'last_speaker': 'ufs'})

  decision = decide(state)

  assert isinstance(decision, SpeakerSelected)
  assert decision.party_id != 'ufs'


def test_round_ends_at_max_interventions() -> None:
  turns, end, _ = run_round(
    new_state('PFN', 'UFS', round_number=2, max_per_round=3),
    {'pfn': ['@UFS'], 'ufs': ['@PFN']},
  )

  assert len(turns) == 3
  assert end.reason == 'max_interventions'


def test_per_agent_cap_formula() -> None:
  assert per_agent_cap(10, 2) == 6
  assert per_agent_cap(10, 3) == 5
  assert per_agent_cap(1, 4) == 2


def test_monopoly_guard_limits_each_agent_per_round() -> None:
  # Everyone keeps mentioning PFN; PFN must stop at its cap.
  state = new_state('PFN', 'UFS', 'MFC', 'AFL', round_number=2)
  cap = per_agent_cap(10, 4)

  turns, _, _ = run_round(
    state,
    {'ufs': ['@PFN'], 'mfc': ['@PFN'], 'afl': ['@PFN'], 'pfn': ['@UFS @MFC']},
  )

  counts = {p: speakers(turns).count(p) for p in set(speakers(turns))}
  assert max(counts.values()) <= cap
  assert counts['pfn'] == cap


def test_ping_pong_between_two_parties_terminates() -> None:
  turns, end, _ = run_round(
    new_state('PFN', 'UFS', 'MFC', round_number=2, max_per_round=10),
    {'pfn': ['@UFS'], 'ufs': ['@PFN']},
  )

  assert len(turns) <= 10
  assert isinstance(end, EndRound)


def test_balance_prefers_fewest_then_least_recent_then_order() -> None:
  state = new_state('PFN', 'UFS', 'MFC', round_number=2)
  state = apply_intervention(state, 'mfc', '')

  assert decide(state) == SpeakerSelected(party_id='pfn', reason='balance')
  state = apply_intervention(state, 'pfn', '')
  assert decide(state) == SpeakerSelected(party_id='ufs', reason='balance')


def test_moderator_directive_has_priority_and_is_consumed() -> None:
  state = new_state('PFN', 'UFS', 'MFC').model_copy(
    update={'moderator_directive': 'mfc'}
  )

  first = decide(state)
  state = apply_intervention(state, 'mfc', '')

  assert first == SpeakerSelected(party_id='mfc', reason='moderator_priority')
  assert state.moderator_directive is None
  assert decide(state) == SpeakerSelected(party_id='pfn', reason='opening')


def test_moderator_directive_ignored_when_target_at_cap() -> None:
  state = new_state('PFN', 'UFS', round_number=2, max_per_round=10)
  # cap for (10, 2) is 6: pfn reaches it while the round is still open.
  for speaker in ['pfn', 'ufs', 'pfn', 'ufs', 'pfn', 'pfn', 'pfn', 'pfn']:
    state = apply_intervention(state, speaker, '')
  state = state.model_copy(update={'moderator_directive': 'pfn'})

  decision = decide(state)

  # The capped target cannot take the directive; everyone has spoken.
  assert state.count('pfn') == state.cap == 6
  assert decision == EndRound(reason='all_spoke')


def test_start_round_resets_round_but_keeps_last_speaker() -> None:
  state = new_state('PFN', 'UFS')
  state = apply_intervention(state, 'pfn', '@UFS')

  next_round = start_round(state, 2)

  assert next_round.round_number == 2
  assert next_round.interventions == ()
  assert next_round.pending_replies == ()
  assert next_round.last_speaker == 'pfn'
  assert decide(next_round) == SpeakerSelected(party_id='ufs', reason='balance')


@pytest.mark.parametrize('max_per_round', [1, 2, 3, 7])
def test_two_participant_edge_cases(max_per_round: int) -> None:
  state = new_state('PFN', 'UFS', round_number=1, max_per_round=max_per_round)

  turns, end, _ = run_round(state, {'pfn': ['@UFS'], 'ufs': ['@PFN']})

  order = speakers(turns)
  # Mutual mentions keep the exchange going until the round limit.
  assert len(order) == max_per_round
  assert end.reason == 'max_interventions'
  assert all(a != b for a, b in pairwise(order))
  assert order[0] == 'pfn'
  assert isinstance(end, EndRound)


def test_state_is_json_round_trippable() -> None:
  state = apply_intervention(new_state('PFN', 'UFS'), 'pfn', '@UFS')

  restored = CoordinatorState.model_validate_json(state.model_dump_json())

  assert restored == state


def test_state_requires_two_unique_participants() -> None:
  with pytest.raises(ValidationError):
    new_state('PFN')
  with pytest.raises(ValidationError):
    CoordinatorState(
      participants=(
        ParticipantRef(party_id='a', acronym='AA'),
        ParticipantRef(party_id='a', acronym='BB'),
      ),
      round_number=1,
      max_interventions_per_round=3,
    )


def test_unknown_speaker_is_rejected() -> None:
  with pytest.raises(ValueError, match='ghost'):
    apply_intervention(new_state('PFN', 'UFS'), 'ghost', '')


def test_default_rules_order() -> None:
  assert [rule.name for rule in default_rules()] == [
    'moderator_priority',
    'pending_reply',
    'reply_request',
    'opening',
    'balance',
  ]


def test_always_terminates_under_random_mentions() -> None:
  rng = random.Random(20260601)
  acronym_pool = ['PFN', 'UFS', 'MFC', 'AFL', 'BCD']
  for _ in range(500):
    n = rng.randint(2, 5)
    acronyms = acronym_pool[:n]
    max_per_round = rng.randint(1, 15)
    cap = math.ceil(max_per_round / n) + 1
    state = new_state(
      *acronyms,
      round_number=rng.randint(1, 3),
      max_per_round=max_per_round,
    ).model_copy(update={'last_speaker': rng.choice([None, 'pfn'])})
    counts: dict[str, int] = {}
    last = state.last_speaker
    for _step in range(max_per_round + 1):
      decision: Decision = decide(state)
      if isinstance(decision, EndRound):
        break
      speaker = decision.party_id
      counts[speaker] = counts.get(speaker, 0) + 1
      assert counts[speaker] <= cap
      if last is not None and speaker == last:
        others = [
          a.lower()
          for a in acronyms
          if a.lower() != last and counts.get(a.lower(), 0) < cap
        ]
        assert not others, 'consecutive turn despite alternatives'
      mentioned = rng.sample(acronyms, rng.randint(0, n))
      content = ' '.join(f'@{a}' for a in mentioned)
      state = apply_intervention(state, speaker, content)
      last = speaker
    else:
      raise AssertionError('coordinator exceeded max interventions')
    assert sum(counts.values()) <= max_per_round
