"""Phase 5 end to end on the runner (scripted `FakeLLM`, SQLite under
`tmp_path`, no network, no paid calls): a circular exchange detected on
a full run caps the pair in the coordinator, a resumed or restarted run
rebuilds the repetition marks from storage, and the moderator controls
keep working on top of the Phase 5 features (parallel openings, direct
challenges, budget holds).
"""

import asyncio
import math
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

from agora.api.queries import load_diagnostics
from agora.debate.challenges import ChallengeStatus
from agora.debate.commands import ModeratorCommand
from agora.debate.models import DebateStatus, InterventionKind, RoundStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.litellm_client import LiteLLMClient
from agora.llm.ports import LLMRequest
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.coordinator import CoordinatorState, PendingChallenge
from agora.orchestration.coordinator.coordinator import explain
from agora.orchestration.events import DebateEvent
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import load_personas
from tests.orchestration import test_runner
from tests.orchestration.test_pause_resume import (
  GatedBus,
  recover,
  service_for,
)
from tests.orchestration.test_repetition_runs import Scripted, with_settings
from tests.orchestration.test_runner import PARTY_IDS, Env

env = test_runner.env

A, B, C = PARTY_IDS[:3]
ACRONYMS = {p.party.id: p.party.acronym for p in load_personas()}
# Plain challenges (no question mark, no clarification cue): answering
# them never exempts a turn from the circularity check.
LINES = {
  A: f'@{ACRONYMS[B]} su plan de vivienda no cuadra con las cuentas.',
  B: f'@{ACRONYMS[A]} su propuesta de transporte ignora a los barrios.',
}


@pytest.fixture(autouse=True)
def _fake_backend_only(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
  """Any call into the real provider adapter fails the test."""

  def refuse(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError('the litellm adapter must never be used')

  for name in ('__init__', 'complete', 'stream'):
    monkeypatch.setattr(LiteLLMClient, name, refuse)
  yield


class Circular:
  """`A` and `B` throw the same challenge at each other on every turn;
  anyone else answers with the regular fake responder."""

  def __init__(self) -> None:
    self.base = SpanishDebateResponder()

  def __call__(self, request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'intervention':
      return self.base(request)
    return LINES.get(request.metadata['agent_id']) or self.base(request)


async def run_circular(env: Env) -> FakeLLM:
  await env.create(
    rounds=2,
    max_interventions_per_round=6,
    party_ids=(A, B, C),
    parallel_openings=False,
  )
  llm = FakeLLM(responder=Circular())
  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')
  return llm


async def coordinators(env: Env, saver: Any = None) -> list[dict[str, Any]]:
  """Coordinator states of every checkpoint, oldest first."""
  found: list[dict[str, Any]] = []
  async for item in (saver or env.saver).alist(
    {'configurable': {'thread_id': 'd1'}}
  ):
    value = item.checkpoint['channel_values'].get('coordinator')
    if isinstance(value, dict):
      found.append(value)
  return list(reversed(found))


def circular_env(env: Env) -> Env:
  # The anti-loop exchange cap and the hybrid coordinator stay out of
  # the way: only the repetition signals shape the order.
  return with_settings(
    env, max_pair_exchanges=10, hybrid_coordination_enabled=False
  )


async def test_a_circular_exchange_is_flagged_and_caps_the_pair(
  env: Env,
) -> None:
  env = circular_env(env)

  await run_circular(env)

  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  speakers = [(t.round_number, t.speaker_id) for t in turns]
  # A opens and challenges B, B answers and challenges back, A repeats
  # itself (its repeated challenge is dropped), C opens; in round 2 B
  # speaks first and repeats itself: B1, A1, B2 repeated A2.
  assert speakers[:5] == [(1, A), (1, B), (1, A), (1, C), (2, B)]
  a1, b1, a2, _, b2 = turns[:5]
  # The published text is exactly what the model said.
  assert (a2.content, b2.content) == (a1.content, b1.content)
  flags = await SqliteRepetitionFlagRepository(env.conn).list_for_debate('d1')
  [circular] = [f for f in flags if f.kind == 'circular_exchange']
  assert circular.intervention_id == b2.id
  assert circular.speaker_id == B and circular.counterpart_id == A
  assert circular.compared_intervention_id == b1.id
  assert {f.kind for f in flags if f.intervention_id == b2.id} == {
    'exact',
    'circular_exchange',
    'repeated_challenge',
  }
  traced = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  assert [
    e.intervention_id
    for e in traced
    if e.kind == 'repetition' and e.payload['kind'] == 'circular_exchange'
  ] == [b2.id]
  flagged = [
    e.payload['kind']
    for e in env.bus.of_type('intervention.flagged')
    if e.intervention_id == b2.id
  ]
  assert 'circular_exchange' in flagged

  # The coordinator state right after B2 caps the pair for the rest of
  # round 2 and marks B: a challenge between A and B no longer drives
  # the order, while C's still would.
  states = [CoordinatorState.model_validate(s) for s in await coordinators(env)]
  capped = [s for s in states if s.circular_pairs]
  assert capped and all(s.round_number == 2 for s in capped)
  state = capped[0]
  assert state.circular_pairs == (tuple(sorted((A, B))),)
  assert B in state.repetition_flagged
  assert state.pair_capped(A, B)
  owed = state.model_copy(
    update={
      'challenges': (
        PendingChallenge(id=99, source=A, target=B, round_number=2),
      ),
      'challenge_tracking': True,
      'last_speaker': C,
    }
  )
  assert explain(owed).rule != 'pending_reply'
  other = owed.model_copy(
    update={
      'challenges': (
        PendingChallenge(id=99, source=C, target=B, round_number=2),
      ),
    }
  )
  assert explain(other).rule == 'pending_reply'
  # A new round lifts the cap.
  assert all(not s.circular_pairs for s in states if s.round_number == 1)


async def test_a_resumed_round_rebuilds_the_circular_pair(env: Env) -> None:
  env = circular_env(env)
  # Held at B2's first flag (every flag row of B2 is already stored).
  env.bus = GatedBus('intervention.flagged', nth=3)
  await env.create(
    rounds=2,
    max_interventions_per_round=6,
    party_ids=(A, B, C),
    parallel_openings=False,
  )
  runner = env.runner(FakeLLM(responder=Circular()))
  await runner.start('d1')
  await asyncio.wait_for(env.bus.reached.wait(), 30)
  assert await runner.pause('d1') is True
  env.bus.release.set()
  before = await coordinators(env)
  flags = await SqliteRepetitionFlagRepository(env.conn).list_for_debate('d1')
  assert 'circular_exchange' in {f.kind for f in flags}
  # The pause landed before the graph recorded B2's check.
  assert not any(s.get('circular_pairs') for s in before)

  await runner.resume('d1')
  await runner.wait('d1')

  assert (await env.debate()).status is DebateStatus.FINISHED
  resumed = [
    CoordinatorState.model_validate(s)
    for s in (await coordinators(env))[len(before) :]
  ]
  # `initialize` replays the open round 2 (B2 only): the pair is capped
  # and B marked before any new turn is chosen, and it stays so.
  replayed = [s for s in resumed if [t.speaker for t in s.interventions] == [B]]
  assert replayed
  for state in replayed:
    assert state.round_number == 2
    assert state.circular_pairs == (tuple(sorted((A, B))),)
    assert B in state.repetition_flagged
  assert all(s.circular_pairs for s in resumed if s.interventions)


@pytest.mark.parametrize('restart', [False, True])
async def test_a_resumed_debate_keeps_the_flagged_party_last(
  env: Env, restart: bool
) -> None:
  # T7's scenario: in round 3, A and B tie on turns and A spoke less
  # recently, but A's last turn was flagged, so B goes first. Paused
  # between rounds 2 and 3, the mark must come back from storage.
  env = with_settings(env, hybrid_coordination_enabled=False)
  env.bus = GatedBus('round.verified', nth=2)
  await env.create(
    rounds=3,
    max_interventions_per_round=4,
    party_ids=(A, B, C),
    parallel_openings=False,
  )
  runner = env.runner(FakeLLM(responder=Scripted()))
  await runner.start('d1')
  await asyncio.wait_for(env.bus.reached.wait(), 30)
  assert await runner.pause('d1') is True
  env.bus.release.set()
  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  assert {t.round_number for t in turns} == {1, 2}
  flags = await SqliteRepetitionFlagRepository(env.conn).list_for_debate('d1')
  last_of_a = [t for t in turns if t.speaker_id == A][-1]
  assert last_of_a.id in {f.intervention_id for f in flags}

  if restart:
    await recover(env)
    async with open_checkpointer(env.settings.checkpoints_path) as saver:
      second = DebateRunner(
        settings=env.settings,
        inner_llm=FakeLLM(responder=Scripted()),
        sink=env.bus,
        checkpointer=saver,
      )
      await second.resume('d1')
      await second.wait('d1')
  else:
    await runner.resume('d1')
    await runner.wait('d1')

  assert (await env.debate()).status is DebateStatus.FINISHED
  after = await SqliteDebateRepository(env.conn).list_interventions('d1')
  round_three = [t for t in after if t.round_number == 3]
  assert round_three[0].speaker_id == B


class HoldingBus(test_runner.RecordingBus):
  """Holds the task after publishing the `nth` next event of the armed
  type, until `release` is set."""

  def __init__(self) -> None:
    super().__init__()
    self.reached = asyncio.Event()
    self.release = asyncio.Event()
    self._type: str | None = None
    self._left = 0

  def arm(self, type: str, nth: int = 1) -> None:
    self._type, self._left = type, nth
    self.reached.clear()
    self.release.clear()

  async def publish(
    self,
    type: Any,
    debate_id: str,
    payload: dict[str, Any],
    *,
    intervention_id: str | None = None,
  ) -> DebateEvent:
    event = await super().publish(
      type, debate_id, payload, intervention_id=intervention_id
    )
    if type == self._type:
      self._left -= 1
      if self._left == 0:
        self._type = None
        self.reached.set()
        await self.release.wait()
    return event


def controls_llm() -> FakeLLM:
  """A's opening challenges B; every turn is long enough to be cut."""
  base = SpanishDebateResponder()

  def respond(request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'intervention':
      return base(request)
    lead = LINES[A] if request.metadata['agent_id'] == A else base(request)
    return f'{lead} ' + 'Palabra ' * 20

  return FakeLLM(responder=respond, chunk_delay_seconds=0.002)


def order(type: Any, command_id: str, **payload: Any) -> ModeratorCommand:
  return ModeratorCommand(type=type, command_id=command_id, payload=payload)


async def test_moderator_controls_work_on_top_of_phase5_features(
  env: Env,
) -> None:
  env = with_settings(env, fake_price_usd_per_1k_tokens=Decimal('1'))
  bus = HoldingBus()
  env.bus = bus
  await env.create(
    rounds=2,
    max_interventions_per_round=6,
    party_ids=(A, B, C),
    max_cost_eur=Decimal('5'),
  )
  runner = env.runner(controls_llm())
  service = service_for(env, runner)

  async def accepted(command: ModeratorCommand) -> None:
    outcome = await service.handle('d1', command)
    assert outcome.status == 'accepted', (outcome.code, outcome.message)

  async def status() -> tuple[DebateStatus, str | None]:
    debate = await env.debate()
    return debate.status, debate.status_reason

  # 1. Pause while the three openings stream at once, then resume.
  bus.arm('intervention.token')
  await accepted(order('start', 'c-start'))
  await asyncio.wait_for(bus.reached.wait(), 30)
  live = {e.intervention_id for e in env.bus.of_type('intervention.started')}
  assert len(live) == 3
  await accepted(order('pause', 'c-pause-1'))
  bus.release.set()
  assert await status() == (DebateStatus.PAUSED, 'moderator_pause')
  repo = SqliteDebateRepository(env.conn)
  assert await repo.list_interventions('d1') == []
  cancelled = {
    e.intervention_id for e in env.bus.of_type('intervention.cancelled')
  }
  assert cancelled == live

  # 2. Resume; pause again as B is about to answer A's challenge.
  bus.arm('intervention.started', nth=4)
  await accepted(order('resume', 'c-resume-1'))
  await asyncio.wait_for(bus.reached.wait(), 30)
  await accepted(order('pause', 'c-pause-2'))
  bus.release.set()
  openings = await repo.list_interventions('d1')
  assert [t.speaker_id for t in openings] == [A, B, C]
  assert not cancelled & {t.id for t in openings}
  challenges = SqliteChallengeRepository(env.conn)
  [pending] = await challenges.list_for_debate('d1')
  assert (pending.source_agent_id, pending.target_agent_id) == (A, B)
  assert pending.status is ChallengeStatus.PENDING

  # 3. A topic change drops the pending challenge.
  await accepted(order('change_topic', 'c-topic', topic='¿Y el empleo?'))
  [dropped] = await challenges.list_for_debate('d1')
  assert dropped.status is ChallengeStatus.DROPPED
  assert dropped.reason == 'topic_changed'
  rows = await repo.list_interventions('d1')
  assert rows[-1].kind is InterventionKind.TOPIC_CHANGE

  # 4. Lower the budget to what is committed while the next turn is
  # held: the following call is refused and the debate pauses.
  bus.arm('intervention.completed')
  await accepted(order('resume', 'c-resume-2'))
  await asyncio.wait_for(bus.reached.wait(), 30)
  guard = runner._runs['d1'].context.budget  # type: ignore[union-attr]
  assert guard is not None
  # Rounded up to the cent: far below the next turn's reservation.
  limit = math.ceil(guard.committed * 100) / 100
  await accepted(order('set_budget', 'c-budget', max_cost_eur=limit))
  bus.release.set()
  await runner.wait('d1')
  assert await status() == (DebateStatus.PAUSED, 'budget_exhausted')
  total = await SqliteCostRepository(env.conn).total_for_debate('d1')
  assert total <= Decimal(str(limit))

  # 5. Stop from the budget pause.
  await accepted(order('stop', 'c-stop'))
  assert await status() == (DebateStatus.STOPPED, 'moderator_stop')
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert rounds[-1].status is RoundStatus.CANCELLED

  traced = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  kinds = [e.kind for e in traced]
  for kind in ('openings_batch', 'budget_paused'):
    assert kind in kinds, kinds
  # Moderator commands and topic changes are not trace kinds written
  # today (see the docs); the dropped challenge is.
  assert [
    (e.payload['event'], e.payload.get('reason'))
    for e in traced
    if e.kind == 'challenge' and e.payload['event'] == 'dropped'
  ] == [('dropped', 'topic_changed')]
  diagnostics = await load_diagnostics(env.conn, 'd1')
  warnings = {w.kind for w in diagnostics.warnings}
  assert {'budget_paused', 'challenge_dropped'} <= warnings
  assert Decimal(diagnostics.total.cost_eur) == total
