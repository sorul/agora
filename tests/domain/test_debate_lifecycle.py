import pytest

from agora.debate.errors import InvalidStatusTransitionError
from agora.debate.lifecycle import (
  STOPPABLE_WITHOUT_TASK,
  TERMINAL_STATUSES,
  TRANSITIONS,
  can_transition,
  ensure_transition,
  sources_of,
)
from agora.debate.models import DebateStatus as S

ALLOWED = [
  (S.CREATED, S.RUNNING),
  (S.CREATED, S.STOPPED),
  (S.CREATED, S.FAILED),
  (S.RUNNING, S.PAUSING),
  (S.RUNNING, S.PAUSED),
  (S.RUNNING, S.AWAITING_VERIFICATION),
  (S.RUNNING, S.STOPPED),
  (S.RUNNING, S.FINISHED),
  (S.RUNNING, S.FAILED),
  (S.RUNNING, S.INTERRUPTED),
  (S.PAUSING, S.PAUSED),
  (S.PAUSING, S.STOPPED),
  (S.PAUSING, S.FAILED),
  (S.PAUSED, S.RUNNING),
  (S.PAUSED, S.STOPPED),
  (S.AWAITING_VERIFICATION, S.RUNNING),
  (S.AWAITING_VERIFICATION, S.FINISHED),
  (S.AWAITING_VERIFICATION, S.STOPPED),
  (S.AWAITING_VERIFICATION, S.FAILED),
  (S.INTERRUPTED, S.RUNNING),
  (S.INTERRUPTED, S.STOPPED),
]

REJECTED = [
  (S.CREATED, S.FINISHED),
  (S.CREATED, S.PAUSED),
  (S.CREATED, S.AWAITING_VERIFICATION),
  (S.PAUSING, S.RUNNING),
  (S.PAUSED, S.FINISHED),
  (S.PAUSED, S.PAUSING),
  (S.INTERRUPTED, S.FINISHED),
  (S.FINISHED, S.RUNNING),
  (S.STOPPED, S.RUNNING),
  (S.FAILED, S.RUNNING),
  (S.STOPPED, S.STOPPED),
  (S.FINISHED, S.FINISHED),
]


def test_every_status_has_an_entry() -> None:
  assert set(TRANSITIONS) == set(S)


def test_pausing_is_a_persisted_status() -> None:
  assert S('pausing') is S.PAUSING


@pytest.mark.parametrize(('source', 'target'), ALLOWED)
def test_allowed_transitions(source: S, target: S) -> None:
  assert can_transition(source, target)
  ensure_transition(source, target, debate_id='d1')


@pytest.mark.parametrize(('source', 'target'), REJECTED)
def test_rejected_transitions_raise_a_typed_error(source: S, target: S) -> None:
  assert not can_transition(source, target)
  with pytest.raises(InvalidStatusTransitionError) as raised:
    ensure_transition(source, target, debate_id='d1')
  assert raised.value.debate_id == 'd1'
  assert raised.value.source is source
  assert raised.value.target is target


def test_terminal_statuses_have_no_way_out() -> None:
  assert {S.STOPPED, S.FINISHED, S.FAILED} == TERMINAL_STATUSES
  for status in TERMINAL_STATUSES:
    assert not any(can_transition(status, target) for target in S)


@pytest.mark.parametrize(
  'status', sorted(set(S) - {S.STOPPED, S.FINISHED, S.FAILED})
)
def test_same_state_writes_are_idempotent_for_live_statuses(
  status: S,
) -> None:
  assert can_transition(status, status)


def test_sources_of_lists_every_status_that_may_reach_the_target() -> None:
  assert sources_of(S.PAUSED) == {S.RUNNING, S.PAUSING, S.PAUSED}
  assert sources_of(S.CREATED) == {S.CREATED}


def test_a_debate_without_a_task_can_be_stopped_when_it_waits() -> None:
  assert {
    S.PAUSING,
    S.PAUSED,
    S.AWAITING_VERIFICATION,
    S.INTERRUPTED,
  } == STOPPABLE_WITHOUT_TASK
  assert all(can_transition(s, S.STOPPED) for s in STOPPABLE_WITHOUT_TASK)
