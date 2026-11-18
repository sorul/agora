"""The debate lifecycle: the one table of allowed status transitions.

Every status write goes through it (`DebateRepository.update_status`
checks it atomically against the persisted status, startup recovery
validates its own targets with `ensure_transition`). `created` is only
ever the initial status of a new debate.

- `stopped`, `finished` and `failed` are terminal: nothing leaves them.
- A same-state write of a live (non-terminal) status is an idempotent
  no-op that only replaces the reason: a retried verification is
  `running` before the graph sets `running` again, and a pause while
  `paused` must not fail.
- `created` may also end as `stopped` or `failed` when its first run is
  cancelled or crashes before the graph marks it `running`.
- `awaiting_verification` may become `failed` when the moderator's skip
  hits an internal error before the next round starts.
"""

from collections.abc import Mapping

from agora.debate.errors import InvalidStatusTransitionError
from agora.debate.models import DebateStatus as S

TERMINAL_STATUSES: frozenset[S] = frozenset({S.STOPPED, S.FINISHED, S.FAILED})

# Targets reachable from each status, same-state writes excluded (see
# `can_transition`).
TRANSITIONS: Mapping[S, frozenset[S]] = {
  S.CREATED: frozenset({S.RUNNING, S.STOPPED, S.FAILED}),
  S.RUNNING: frozenset(
    {
      S.PAUSING,
      S.PAUSED,
      S.AWAITING_VERIFICATION,
      S.STOPPED,
      S.FINISHED,
      S.FAILED,
      S.INTERRUPTED,
    }
  ),
  S.PAUSING: frozenset({S.PAUSED, S.STOPPED, S.FAILED}),
  S.PAUSED: frozenset({S.RUNNING, S.STOPPED}),
  S.AWAITING_VERIFICATION: frozenset(
    {S.RUNNING, S.FINISHED, S.STOPPED, S.FAILED}
  ),
  S.INTERRUPTED: frozenset({S.RUNNING, S.STOPPED}),
  S.STOPPED: frozenset(),
  S.FINISHED: frozenset(),
  S.FAILED: frozenset(),
}

# Statuses in which no task runs but `stop` still applies: the debate
# waits for the moderator, so stopping it only persists `stopped`.
STOPPABLE_WITHOUT_TASK: frozenset[S] = frozenset(
  {S.PAUSING, S.PAUSED, S.AWAITING_VERIFICATION, S.INTERRUPTED}
)


def can_transition(source: S, target: S) -> bool:
  if source is target:
    return source not in TERMINAL_STATUSES
  return target in TRANSITIONS[source]


def ensure_transition(source: S, target: S, *, debate_id: str) -> None:
  """Raise `InvalidStatusTransitionError` unless the move is allowed."""
  if not can_transition(source, target):
    raise InvalidStatusTransitionError(debate_id, source, target)


def sources_of(target: S) -> frozenset[S]:
  """Every status from which `target` may be written."""
  return frozenset(s for s in S if can_transition(s, target))
