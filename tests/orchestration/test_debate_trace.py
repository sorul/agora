"""The diagnostic trace written while a debate runs, and its fail-safety."""

import logging
import sqlite3
from decimal import Decimal

from agora.debate.models import DebateStatus
from agora.observability import TraceEvent, current_log_context
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from tests.orchestration.test_runner import Env, FailingLLM, env, fake_llm

__all__ = ['env']


def runner_with(env: Env, inner: object, **kwargs: object) -> DebateRunner:
  return DebateRunner(
    settings=env.settings,
    inner_llm=inner,  # type: ignore[arg-type]
    sink=env.bus,
    checkpointer=env.saver,
    **kwargs,  # type: ignore[arg-type]
  )


async def test_speaker_selection_is_traced_in_order(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    rounds=1,
    max_interventions_per_round=4,
    max_words_per_intervention=30,
  )
  runner = env.runner(fake_llm())

  await runner.start('d1')
  await runner.wait('d1')

  trace = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  selected = [e for e in trace if e.kind == 'speaker_selected']
  assert [e.agent_id for e in selected] == [i.speaker_id for i in interventions]
  assert all(e.round_number == 1 for e in selected)
  assert selected[0].payload['reason'] == 'opening'
  assert [e.id for e in trace] == sorted(e.id for e in trace)  # type: ignore[type-var]


async def test_budget_pause_is_traced(env: Env) -> None:
  env.settings = env.settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal('1')}
  )
  await env.create(
    rounds=3, max_cost_eur=Decimal('1.0'), max_words_per_intervention=30
  )
  runner = env.runner(fake_llm())

  await runner.start('d1')
  await runner.wait('d1')

  trace = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  assert trace[-1].kind == 'budget_paused'
  assert trace[-1].payload == {'reason': 'budget_exhausted'}


class ContextCapture(logging.Handler):
  """Records each event name with the ids bound when it was logged."""

  def __init__(self) -> None:
    super().__init__(logging.INFO)
    self.seen: list[tuple[str, dict[str, str]]] = []

  def emit(self, record: logging.LogRecord) -> None:
    event = getattr(record, 'event', None)
    if event is not None:
      self.seen.append((str(event), current_log_context()))


async def test_llm_failure_is_traced_and_logged_with_debate_id(
  env: Env,
) -> None:
  await env.create()
  runner = env.runner(FailingLLM())
  capture = ContextCapture()
  agora_logger = logging.getLogger('agora')
  level = agora_logger.level
  agora_logger.addHandler(capture)
  agora_logger.setLevel(logging.INFO)
  try:
    await runner.start('d1')
    await runner.wait('d1')
  finally:
    agora_logger.removeHandler(capture)
    agora_logger.setLevel(level)

  trace = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  assert trace[-1].kind == 'execution_failed'
  assert trace[-1].payload['reason'] == 'llm_provider_error'
  events = dict(capture.seen)
  assert events['debate.failed']['debate_id'] == 'd1'
  assert events['coordinator.decision']['debate_id'] == 'd1'
  assert events['coordinator.decision']['round_id'] == '1'
  assert 'agent_id' in events['coordinator.decision']


class BrokenStore:
  def __init__(self) -> None:
    self.attempts = 0

  async def append(self, event: TraceEvent) -> None:
    self.attempts += 1
    raise sqlite3.OperationalError('disk I/O error')

  async def close(self) -> None:
    raise sqlite3.OperationalError('disk I/O error')


async def test_trace_failures_never_stop_a_debate(env: Env) -> None:
  await env.create(
    rounds=2, max_interventions_per_round=4, max_words_per_intervention=30
  )
  store = BrokenStore()

  async def open_trace() -> BrokenStore:
    return store

  runner = runner_with(env, fake_llm(), open_trace=open_trace)

  await runner.start('d1')
  await runner.wait('d1')

  debate = await env.debate()
  assert debate.status is DebateStatus.FINISHED
  assert store.attempts > 0


async def test_unopenable_trace_store_never_stops_a_debate(env: Env) -> None:
  await env.create(rounds=1, max_words_per_intervention=30)

  async def open_trace() -> BrokenStore:
    raise sqlite3.OperationalError('unable to open database file')

  runner = runner_with(env, fake_llm(), open_trace=open_trace)

  await runner.start('d1')
  await runner.wait('d1')

  assert (await env.debate()).status is DebateStatus.FINISHED
