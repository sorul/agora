import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import aiosqlite
import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agora.config import Settings
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  RoundStatus,
)
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse, StreamEvent
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.event_bus import EventBus, InMemoryEventSequenceStore
from agora.orchestration.events import DebateEvent, EventType
from agora.orchestration.runner import (
  DebateAlreadyRunningError,
  DebateNotStartableError,
  DebateRunner,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.personas.seed import load_personas, seed_personas

PARTY_IDS = tuple(p.party.id for p in load_personas())[:4]


class RecordingBus(EventBus):
  def __init__(self, **kwargs: Any) -> None:
    super().__init__(**kwargs)
    self.events: list[DebateEvent] = []
    # Called synchronously after each published event.
    self.hooks: list[Callable[[DebateEvent], None]] = []

  async def publish(
    self,
    type: EventType,
    debate_id: str,
    payload: dict[str, Any],
    *,
    intervention_id: str | None = None,
  ) -> DebateEvent:
    event = await super().publish(
      type, debate_id, payload, intervention_id=intervention_id
    )
    self.events.append(event)
    for hook in list(self.hooks):
      hook(event)
    return event

  def of_type(self, type: EventType) -> list[DebateEvent]:
    return [e for e in self.events if e.type == type]


# A thread error after a test (an aiosqlite write outliving the event
# loop) fails the test module that sets `pytestmark = NO_THREAD_ERRORS`.
NO_THREAD_ERRORS = pytest.mark.filterwarnings(
  'error::pytest.PytestUnhandledThreadExceptionWarning'
)


@dataclass
class Env:
  conn: aiosqlite.Connection
  saver: AsyncSqliteSaver
  bus: RecordingBus
  settings: Settings
  # Shut down by the fixture: no run or background trace write outlives
  # the test's event loop.
  runners: list[DebateRunner] = field(default_factory=list)

  def track(self, runner: DebateRunner) -> DebateRunner:
    if runner not in self.runners:
      self.runners.append(runner)
    return runner

  def runner(self, inner: Any) -> DebateRunner:
    return self.track(
      DebateRunner(
        settings=self.settings,
        inner_llm=inner,
        sink=self.bus,
        checkpointer=self.saver,
      )
    )

  async def close_runners(self) -> None:
    await close_runners(self.runners)

  async def create(self, debate_id: str = 'd1', **config: Any) -> Debate:
    # No retrieval here, and fact-checking off unless a test asks for it:
    # these tests exercise the run itself, not the verification.
    config.setdefault('fact_check_enabled', False)
    debate = Debate(
      id=debate_id,
      topic='¿Cómo mejorar el acceso a la vivienda?',
      party_ids=config.pop('party_ids', PARTY_IDS),
      config=DebateConfig(**config),
    )
    await SqliteDebateRepository(self.conn).add(debate)
    return debate

  async def debate(self, debate_id: str = 'd1') -> Debate:
    debate = await SqliteDebateRepository(self.conn).get(debate_id)
    assert debate is not None
    return debate


async def close_runners(runners: list[DebateRunner]) -> None:
  """Stop every run, then wait for the background trace writes, so none
  outlives the test's event loop (fixture teardown)."""
  for runner in runners:
    with contextlib.suppress(Exception):
      await runner.shutdown()
    await runner.flush_traces()


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
  settings = Settings(_env_file=None, data_dir=tmp_path)
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  async with open_checkpointer(settings.checkpoints_path) as saver:
    env = Env(conn, saver, RecordingBus(), settings)
    try:
      yield env
    finally:
      await env.close_runners()
  await conn.close()


def fake_llm(*, delay: float = 0.0) -> FakeLLM:
  return FakeLLM(responder=SpanishDebateResponder(), chunk_delay_seconds=delay)


async def test_full_debate_runs_to_completion(env: Env) -> None:
  # Sequential openings: this checks that turns never interleave (the
  # parallel variant is in test_parallel_openings).
  await env.create(
    parallel_openings=False,
    max_words_per_intervention=30,
  )
  llm = fake_llm()
  runner = env.runner(llm)

  await runner.start('d1')
  await run_until(env, runner, rounds=2)

  debate = await env.debate()
  assert debate.status is DebateStatus.STOPPED
  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  sequences = [i.sequence for i in interventions]
  assert sequences == list(range(1, len(interventions) + 1))
  for number in (1, 2):
    in_round = [i for i in interventions if i.round_number == number]
    assert 0 < len(in_round) <= 6
  assert all(len(i.content.split()) <= 30 for i in interventions)
  assert all(i.citations == () for i in interventions)
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [
    *[RoundStatus.COMPLETED] * 2,
    RoundStatus.CANCELLED,
  ]

  started = env.bus.of_type('intervention.started')
  assert any(e.payload['reason'] == 'pending_reply' for e in started)
  assert any(e.payload['addressed_by'] for e in started)
  assert len(env.bus.of_type('intervention.completed')) == len(interventions)

  seqs = [e.seq for e in env.bus.events]
  assert seqs == sorted(set(seqs))
  assert_no_interleaving(env.bus.events)
  assert env.bus.events[-1].type == 'debate.status'
  assert env.bus.events[-1].payload['status'] == 'stopped'

  all_costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert len(env.bus.of_type('cost.updated')) == len(all_costs)
  # The hybrid coordinator broke a real balance tie: its calls are
  # metered under the `coordinator` system agent.
  coordination = [c for c in all_costs if c.agent_id == 'coordinator']
  assert coordination and all(
    c.purpose == 'coordination' and c.intervention_id is None
    for c in coordination
  )
  costs = [c for c in all_costs if c.purpose == 'intervention']
  turns = [r for r in llm.requests if r.metadata['purpose'] == 'intervention']
  assert len(costs) == len(interventions) == len(turns)
  assert {c.intervention_id for c in costs} == {i.id for i in interventions}

  request = llm.requests[0]
  assert request.metadata['purpose'] == 'intervention'
  assert request.metadata['agent_acronym'] == 'PSOE'
  assert request.metadata['max_words'] == '30'
  # ceil(30 words * 1.6 tokens/word * 1.25 headroom)
  assert request.max_tokens == 60

  checkpoint = await env.saver.aget_tuple({'configurable': {'thread_id': 'd1'}})
  assert checkpoint is not None
  assert not runner.is_running('d1')


class HasBus(Protocol):
  @property
  def bus(self) -> RecordingBus: ...


async def run_until(
  env: HasBus,
  runner: DebateRunner,
  debate_id: str = 'd1',
  *,
  rounds: int = 1,
  timeout: float = 60.0,
) -> None:
  """Wait for the run to end by itself (pause, budget, verification
  decision, failure) or, as a debate never finishes by itself, until the
  round after `rounds` starts (so `rounds` rounds are closed and verified
  and the next one is left `cancelled`); then stop it (`stopped`)."""

  async def verified() -> None:
    while not any(
      e.type == 'round.started'
      and e.debate_id == debate_id
      and e.payload['round_number'] > rounds
      for e in env.bus.events
    ):
      await asyncio.sleep(0.005)

  async def valve() -> None:
    # No turn limit: end a round that goes on and on, like a moderator.
    while True:
      await asyncio.sleep(0.005)
      since = 0
      for e in env.bus.events:
        if e.debate_id != debate_id:
          continue
        if e.type == 'round.started':
          since = 0
        elif e.type == 'intervention.completed':
          since += 1
      if since >= 12:
        await runner.end_round(debate_id)
        await asyncio.sleep(0.2)

  stopper: list[asyncio.Future[bool]] = []

  def stop_when_next_round_starts(event: DebateEvent) -> None:
    # Stopping from the event hook lands before the new round's first
    # turn, so the extra round holds no intervention.
    if (
      event.type == 'round.started'
      and event.debate_id == debate_id
      and event.payload['round_number'] > rounds
      and not stopper
    ):
      stopper.append(asyncio.ensure_future(runner.stop(debate_id)))

  env.bus.hooks.append(stop_when_next_round_starts)
  ended = asyncio.ensure_future(runner.wait(debate_id))
  reached = asyncio.ensure_future(verified())
  guard = asyncio.ensure_future(valve())
  try:
    await asyncio.wait(
      {ended, reached}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
    )
  finally:
    reached.cancel()
    guard.cancel()
    env.bus.hooks.remove(stop_when_next_round_starts)
  if not ended.done():
    await runner.stop(debate_id)
    await ended


def assert_no_interleaving(events: list[DebateEvent]) -> None:
  current: str | None = None
  for event in events:
    if event.type == 'intervention.started':
      assert current is None
      current = event.intervention_id
    elif event.type == 'intervention.token':
      assert event.intervention_id == current
    elif event.type in ('intervention.completed', 'intervention.cancelled'):
      assert event.intervention_id == current
      current = None
  assert current is None


async def test_stop_mid_stream_discards_the_partial_intervention(
  env: Env,
) -> None:
  await env.create(parallel_openings=False, max_words_per_intervention=40)
  runner = env.runner(fake_llm(delay=0.01))

  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    async for event in subscription:
      if event.type == 'intervention.token':
        break
  stopped = await runner.stop('d1')

  assert stopped is True
  assert not runner.is_running('d1')
  debate = await env.debate()
  assert debate.status is DebateStatus.STOPPED
  assert debate.status_reason == 'moderator_stop'
  cancelled = env.bus.of_type('intervention.cancelled')
  assert len(cancelled) == 1
  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  assert cancelled[0].intervention_id not in {i.id for i in interventions}
  # The interrupted call stays in the ledger as an incomplete estimate.
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  [interrupted] = [
    c for c in costs if c.intervention_id == cancelled[0].intervention_id
  ]
  assert interrupted.accounting_status == 'incomplete'
  assert interrupted.usage.completion_tokens > 0
  assert all(c.accounting_status == 'actual' for c in costs[:-1])
  last_cost = env.bus.of_type('cost.updated')[-1].payload
  assert last_cost['has_incomplete'] is True
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert rounds[-1].status is RoundStatus.CANCELLED
  assert_no_interleaving(env.bus.events)
  assert env.bus.events[-1].payload == {
    'status': 'stopped',
    'reason': 'moderator_stop',
    'message': 'El moderador ha detenido el debate.',
  }
  assert runner.live('d1') is None


async def test_budget_exhaustion_pauses_without_exceeding_it(
  env: Env,
) -> None:
  env.settings = env.settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal('1')}
  )
  # Room for a few documentary turns (their prompts carry the evidence
  # block and the grounding rules), never for the whole debate.
  await env.create(max_cost_eur=Decimal('3.0'), max_words_per_intervention=30)
  llm = fake_llm()
  runner = env.runner(llm)

  await runner.start('d1')
  await run_until(env, runner, rounds=3)

  debate = await env.debate()
  assert debate.status is DebateStatus.PAUSED
  assert debate.status_reason == 'budget_exhausted'
  costs = SqliteCostRepository(env.conn)
  assert await costs.total_for_debate('d1') <= Decimal('3.0')
  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  assert len(interventions) >= 1
  assert len(llm.requests) == len(interventions)
  error = env.bus.of_type('error')[-1]
  assert error.payload['code'] == 'budget_exhausted'
  assert 'presupuesto' in error.payload['message']
  assert env.bus.of_type('debate.status')[-1].payload['status'] == 'paused'
  assert_no_interleaving(env.bus.events)


async def test_unknown_model_price_pauses_before_any_call(env: Env) -> None:
  env.settings = env.settings.model_copy(
    update={'default_model': 'modelo-inexistente-xyz'}
  )
  await env.create()
  llm = fake_llm()
  runner = env.runner(llm)

  await runner.start('d1')
  await run_until(env, runner, rounds=3)

  debate = await env.debate()
  assert debate.status is DebateStatus.PAUSED
  assert debate.status_reason == 'pricing_unavailable'
  assert llm.requests == []
  assert env.bus.of_type('error')[-1].payload['code'] == 'pricing_unavailable'


class FailingLLM:
  async def complete(self, request: LLMRequest) -> LLMResponse:
    raise LLMProviderError('fallo del proveedor', model='x')

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    raise LLMProviderError('fallo del proveedor', model='x')
    yield  # pragma: no cover


async def test_llm_error_fails_the_debate(env: Env) -> None:
  # Sequential openings: one failed call fails the debate (a parallel
  # opening that fails is retried sequentially, see test_parallel_openings).
  await env.create(parallel_openings=False)
  runner = env.runner(FailingLLM())

  await runner.start('d1')
  await run_until(env, runner, rounds=3)

  debate = await env.debate()
  assert debate.status is DebateStatus.FAILED
  assert debate.status_reason == 'llm_provider_error'
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert rounds[-1].status is RoundStatus.CANCELLED
  assert env.bus.of_type('error')[-1].payload['code'] == 'llm_provider_error'
  assert len(env.bus.of_type('intervention.cancelled')) == 1


async def test_start_is_rejected_while_running_or_after_the_end(
  env: Env,
) -> None:
  await env.create(max_words_per_intervention=40)
  runner = env.runner(fake_llm(delay=0.01))

  await runner.start('d1')
  with pytest.raises(DebateAlreadyRunningError):
    await runner.start('d1')
  await runner.stop('d1')
  with pytest.raises(DebateNotStartableError):
    await runner.start('d1')


async def test_shutdown_stops_every_debate(env: Env) -> None:
  await env.create('d1', max_words_per_intervention=40)
  await env.create('d2', max_words_per_intervention=40)
  runner = env.runner(fake_llm(delay=0.01))
  await runner.start('d1')
  await runner.start('d2')
  await asyncio.sleep(0.05)

  await runner.shutdown()

  for debate_id in ('d1', 'd2'):
    debate = await env.debate(debate_id)
    assert debate.status is DebateStatus.STOPPED
    assert debate.status_reason == 'server_shutdown'
    assert not runner.is_running(debate_id)


async def test_stop_of_an_idle_debate_returns_false(env: Env) -> None:
  await env.create()
  assert await env.runner(fake_llm()).stop('d1') is False


def verbose_llm(*, chunk_chars: int | None = None) -> FakeLLM:
  """Ignores the word limit, like a model that talks too much."""
  words = ' '.join(f'¿palabra{n}?' for n in range(60))
  return FakeLLM(responder=lambda _: words, chunk_chars=chunk_chars)


@pytest.mark.parametrize('chunk_chars', [None, 3])
async def test_interventions_are_cut_at_the_word_limit(
  env: Env, chunk_chars: int | None
) -> None:
  await env.create(max_words_per_intervention=20)
  runner = env.runner(verbose_llm(chunk_chars=chunk_chars))

  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  assert (await env.debate()).status is DebateStatus.STOPPED
  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  assert interventions
  for intervention in interventions:
    assert intervention.truncated is True
    assert intervention.content.split() == [f'¿palabra{n}?' for n in range(20)]
    tokens = [
      e.payload['text']
      for e in env.bus.of_type('intervention.token')
      if e.intervention_id == intervention.id
    ]
    assert ''.join(tokens) == intervention.content
  completed = env.bus.of_type('intervention.completed')
  assert all(e.payload['intervention']['truncated'] for e in completed)
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  # The stream was closed early, before the provider reported usage.
  assert {c.accounting_status for c in costs} == {'incomplete'}
  assert all(c.usage.completion_tokens >= 20 for c in costs)


async def test_an_answer_within_the_limit_is_not_truncated(env: Env) -> None:
  await env.create(max_words_per_intervention=20)
  words = ' '.join(['palabra'] * 20) + '\n'
  runner = env.runner(FakeLLM(responder=lambda _: words))

  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  assert interventions
  assert all(i.truncated is False for i in interventions)
  assert all(i.content == words.strip() for i in interventions)
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert {c.accounting_status for c in costs} == {'actual'}


class SuspendingStore(InMemoryEventSequenceStore):
  """Every reservation suspends, as a real database write does."""

  async def reserve(self, debate_id: str, count: int) -> int:
    await asyncio.sleep(0)
    return await super().reserve(debate_id, count)


async def test_live_text_matches_the_cursor_while_seq_blocks_load(
  env: Env,
) -> None:
  # One reservation per event: every publish suspends before emitting.
  env.bus = RecordingBus(sequence_store=SuspendingStore(), block_size=1)
  await env.create(max_words_per_intervention=20)
  runner = env.runner(fake_llm())
  samples: list[tuple[int, str, str]] = []

  async def sample() -> None:
    while runner.is_running('d1'):
      # What a WebSocket snapshot reads, without suspending in between.
      cursor, live = env.bus.last_seq('d1'), runner.live('d1')
      if live is not None:
        samples.append((cursor, live.intervention_id, live.text))
      await asyncio.sleep(0)

  await runner.start('d1')
  sampler = asyncio.ensure_future(sample())
  await run_until(env, runner, rounds=1)
  await sampler

  assert samples
  for cursor, intervention_id, text in samples:
    started = [
      e
      for e in env.bus.of_type('intervention.started')
      if e.intervention_id == intervention_id
    ]
    assert started[0].seq <= cursor
    tokens = [
      e.payload['text']
      for e in env.bus.of_type('intervention.token')
      if e.intervention_id == intervention_id and e.seq <= cursor
    ]
    assert ''.join(tokens) == text


async def test_interventions_store_the_seq_of_their_completed_event(
  env: Env,
) -> None:
  await env.create(max_words_per_intervention=20)
  runner = env.runner(fake_llm())

  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  completed = {
    e.intervention_id: e.seq for e in env.bus.of_type('intervention.completed')
  }
  assert interventions
  assert {i.id: i.event_seq for i in interventions} == completed
  # The envelope `seq` is the event_seq; the payload does not repeat it.
  assert all(
    'event_seq' not in e.payload['intervention']
    for e in env.bus.of_type('intervention.completed')
  )


async def test_stop_of_a_paused_debate_persists_stopped(env: Env) -> None:
  env.settings = env.settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal('1')}
  )
  await env.create(max_cost_eur=Decimal('1.0'), max_words_per_intervention=30)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await run_until(env, runner, rounds=3)
  assert (await env.debate()).status is DebateStatus.PAUSED

  assert await runner.stop('d1') is True

  debate = await env.debate()
  assert debate.status is DebateStatus.STOPPED
  assert debate.status_reason == 'moderator_stop'
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert rounds[-1].status is RoundStatus.CANCELLED
  completed = env.bus.of_type('round.completed')[-1]
  assert completed.payload['status'] == 'cancelled'
  last = env.bus.of_type('debate.status')[-1]
  assert last.payload['status'] == 'stopped'
  assert last.payload['reason'] == 'moderator_stop'
  assert not runner.is_running('d1')


async def test_stop_of_a_finished_debate_returns_false(env: Env) -> None:
  await env.create(max_words_per_intervention=20)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  assert await runner.stop('d1') is False
  assert (await env.debate()).status is DebateStatus.STOPPED
