"""Parallel opening statements (Phase 5, see
`orchestration.parallel_openings`)."""

import asyncio
import logging
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest

from agora.billing.models import TokenUsage
from agora.debate.models import DebateStatus, InterventionKind
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.ports import (
  LLMRequest,
  LLMResponse,
  StreamCompleted,
  StreamEvent,
  TextDelta,
)
from agora.orchestration.coordinator import (
  CoordinatorState,
  ParticipantRef,
  explain,
  record_turn,
)
from agora.orchestration.events import DebateEvent
from agora.orchestration.parallel_openings import opening_batch
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.orchestration import test_runner
from tests.orchestration.test_moderation import ask, prompt, stored, turns
from tests.orchestration.test_pause_resume import until
from tests.orchestration.test_runner import PARTY_IDS, Env, fake_llm

env = test_runner.env

A, B, C, D = PARTY_IDS[:4]


def key(agent: str) -> str:
  return f'clave{agent.replace("_", "")}'


class OpeningsLLM:
  """Interventions stream `Apertura de <agent> <key> …` word by word,
  after a per-agent delay; other calls go to a plain fake. Records the
  intervention requests and the peak number of concurrent streams."""

  def __init__(
    self,
    *,
    delays: dict[str, float] | None = None,
    fail_once: set[str] | None = None,
    gate: asyncio.Event | None = None,
  ) -> None:
    self.delays = delays or {}
    self.fail_once = set(fail_once or ())
    self.gate = gate
    self.active = 0
    self.peak = 0
    self.requests: list[LLMRequest] = []
    self._other = FakeLLM(responder=lambda r: 'Sin comentarios.')

  async def complete(self, request: LLMRequest) -> LLMResponse:
    return await self._other.complete(request)

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    if request.metadata.get('purpose') != 'intervention':
      async for event in self._other.stream(request):
        yield event
      return
    self.requests.append(request)
    agent = request.metadata['agent_id']
    self.active += 1
    self.peak = max(self.peak, self.active)
    try:
      if agent in self.fail_once:
        self.fail_once.discard(agent)
        raise LLMProviderError('fallo del proveedor', model='x')
      words = f'Apertura de {agent} {key(agent)} sobre vivienda. '.split(' ')
      yield TextDelta(text=words[0] + ' ')
      if self.gate is not None:
        await self.gate.wait()
      await asyncio.sleep(self.delays.get(agent, 0.0))
      for word in words[1:]:
        await asyncio.sleep(0.001)
        if word:
          yield TextDelta(text=word + ' ')
      content = ' '.join(words).strip()
      yield StreamCompleted(
        response=LLMResponse(
          content=content,
          model=request.model or 'fake',
          usage=TokenUsage(prompt_tokens=10, completion_tokens=len(words)),
          finish_reason='stop',
        )
      )
    finally:
      self.active -= 1


PRICED = {'fake_price_usd_per_1k_tokens': Decimal('0.01')}


async def env_rows(env: Env, debate_id: str) -> list[Any]:
  return await SqliteDebateRepository(env.conn).list_interventions(debate_id)


def runner_for(
  env: Env, llm: Any, *, limit: int = 3, **settings: Any
) -> DebateRunner:
  update = {'max_parallel_llm_calls': limit, **settings}
  return DebateRunner(
    settings=env.settings.model_copy(update=update),
    inner_llm=llm,
    sink=env.bus,
    checkpointer=env.saver,
  )


async def create(env: Env, **config: Any) -> None:
  await env.create(
    **{
      'rounds': 1,
      'max_interventions_per_round': 4,
      'max_words_per_intervention': 20,
      'fact_check_enabled': False,
      **config,
    }
  )


async def run(env: Env, runner: DebateRunner) -> None:
  await runner.start('d1')
  await asyncio.wait_for(runner.wait('d1'), 30)


def openings(rows: list[Any]) -> list[Any]:
  return [i for i in turns(rows) if i.kind is InterventionKind.OPENING]


def events(env: Env, *types: str) -> list[DebateEvent]:
  return [e for e in env.bus.events if e.type in types]


REFS = tuple(
  ParticipantRef(party_id=p, acronym=p.upper() * 2) for p in ('a', 'b', 'c')
)


def test_the_batch_holds_every_party_still_owed_an_opening() -> None:
  state = CoordinatorState(
    participants=REFS,
    round_number=1,
    max_interventions_per_round=6,
  )
  assert opening_batch(state) == ('a', 'b', 'c')
  after = record_turn(state, 'a', ())
  assert opening_batch(after) == ('b', 'c')
  assert opening_batch(after.model_copy(update={'round_number': 2})) == ()


def test_a_moderator_directive_is_decided_before_the_openings() -> None:
  state = CoordinatorState(
    participants=REFS,
    round_number=1,
    max_interventions_per_round=6,
    moderator_directive='c',
  )
  # The batch only runs for an `opening` decision.
  assert explain(state).decision.reason == 'moderator_priority'


async def test_openings_stream_concurrently_and_persist_in_order(
  env: Env,
) -> None:
  await create(env)
  # The first opener is the slowest: completion order is D, C, B, A.
  llm = OpeningsLLM(delays={A: 0.2, B: 0.15, C: 0.1, D: 0.0})

  await run(env, runner_for(env, llm, limit=4))

  assert (await env.debate()).status is DebateStatus.FINISHED
  rows = openings(await stored(env))
  assert [i.speaker_id for i in rows] == [A, B, C, D]
  assert [i.sequence for i in rows] == [1, 2, 3, 4]
  assert llm.peak == 4
  completed = [
    e.payload['intervention']['speaker_id']
    for e in env.bus.of_type('intervention.completed')
  ]
  assert completed[:4] == [A, B, C, D]
  # Every opening started before the first one completed.
  first_done = env.bus.events.index(
    env.bus.of_type('intervention.completed')[0]
  )
  assert len(env.bus.of_type('intervention.started')) >= 4
  assert all(
    env.bus.events.index(e) < first_done
    for e in env.bus.of_type('intervention.started')[:4]
  )


async def test_every_opener_gets_the_same_initial_context(env: Env) -> None:
  await create(env, rounds=2)
  llm = OpeningsLLM(delays={A: 0.05})

  await run(env, runner_for(env, llm, limit=4))

  opening_requests = llm.requests[:4]
  assert {r.metadata['agent_id'] for r in opening_requests} == {A, B, C, D}
  for request in opening_requests:
    text = prompt(request)
    others = [p for p in PARTY_IDS[:4] if p != request.metadata['agent_id']]
    assert not any(key(p) in text for p in others)
  # Later turns do see the openings.
  assert any(key(A) in prompt(r) for r in llm.requests[4:])


async def test_streams_are_isolated_by_intervention_id(env: Env) -> None:
  await create(env)
  gate = asyncio.Event()
  llm = OpeningsLLM(delays={A: 0.03, B: 0.01, C: 0.02}, gate=gate)

  async def release_when_all_streams_overlap() -> None:
    while llm.active < 4:
      await asyncio.sleep(0.001)
    gate.set()

  # The gate opens only once four streams are live at the same time, so a
  # sequential run would never open it (and fail on the timeout) instead
  # of depending on wall-clock interleaving.
  releaser = asyncio.create_task(release_when_all_streams_overlap())
  try:
    await asyncio.wait_for(run(env, runner_for(env, llm, limit=4)), 20)
  finally:
    releaser.cancel()
  assert llm.peak == 4

  rows = {i.id: i for i in await stored(env)}
  started = {
    e.intervention_id: e.payload['party_id']
    for e in env.bus.of_type('intervention.started')
  }
  texts: dict[str, str] = {}
  for event in env.bus.of_type('intervention.token'):
    assert event.intervention_id is not None
    texts[event.intervention_id] = (
      texts.get(event.intervention_id, '') + event.payload['text']
    )
  for intervention_id, text in texts.items():
    assert rows[intervention_id].content == text.strip() or (
      rows[intervention_id].content == text
    )
    assert key(started[intervention_id]) in text


async def test_the_concurrency_limit_is_respected(env: Env) -> None:
  await create(env)
  llm = OpeningsLLM(delays={A: 0.05, B: 0.05, C: 0.05, D: 0.05})

  await run(env, runner_for(env, llm, limit=2))

  assert llm.peak == 2
  rows = openings(await stored(env))
  assert [i.speaker_id for i in rows] == [A, B, C, D]


async def test_an_insufficient_budget_refuses_the_batch(
  env: Env, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO, logger='agora.orchestration')
  await create(env)
  probe = OpeningsLLM()
  await run(env, runner_for(env, probe, limit=4, **PRICED))
  [batch] = [
    r
    for r in caplog.records
    if getattr(r, 'event', '') == 'openings.batch_started'
  ]
  reserved = Decimal(batch.reserved_eur)  # type: ignore[attr-defined]
  caplog.clear()

  # Room for two openings, not for the four at once.
  await env.create(
    'd2',
    rounds=1,
    max_interventions_per_round=4,
    max_words_per_intervention=20,
    fact_check_enabled=False,
    max_cost_eur=reserved * Decimal('0.6'),
  )
  llm = OpeningsLLM()
  runner = runner_for(env, llm, limit=4, **PRICED)
  await runner.start('d2')
  await asyncio.wait_for(runner.wait('d2'), 30)

  fallback = [
    r
    for r in caplog.records
    if getattr(r, 'event', '') == 'openings.batch_fallback'
  ]
  assert [r.reason for r in fallback] == ['budget_exhausted']  # type: ignore[attr-defined]
  assert not any(
    getattr(r, 'event', '') == 'openings.batch_started' for r in caplog.records
  )
  # Sequential (each call alone fits): never two calls at once.
  assert llm.peak == 1
  assert openings(await env_rows(env, 'd2'))[0].speaker_id == A
  costs = await SqliteCostRepository(env.conn).list_for_debate('d2')
  assert sum((c.cost_eur for c in costs), Decimal('0')) <= reserved * Decimal(
    '0.6'
  )


async def test_a_pause_mid_batch_cancels_every_call_and_resume_opens(
  env: Env,
) -> None:
  await create(env)
  gate = asyncio.Event()
  llm = OpeningsLLM(gate=gate)
  runner = runner_for(env, llm, limit=3)
  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    seen: set[str] = set()

    def three_streaming(event: DebateEvent) -> bool:
      if event.type == 'intervention.token' and event.intervention_id:
        seen.add(event.intervention_id)
      return len(seen) == 3

    await until(subscription, three_streaming)
  assert await runner.pause('d1') is True
  await runner.wait('d1')

  assert (await env.debate()).status is DebateStatus.PAUSED
  assert await stored(env) == []
  cancelled = {
    e.intervention_id for e in env.bus.of_type('intervention.cancelled')
  }
  assert cancelled == seen
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert len(costs) == 3
  assert {c.accounting_status for c in costs} == {'incomplete'}

  gate.set()
  await runner.resume('d1')
  await asyncio.wait_for(runner.wait('d1'), 30)

  assert (await env.debate()).status is DebateStatus.FINISHED
  rows = openings(await stored(env))
  assert [i.speaker_id for i in rows] == [A, B, C, D]
  assert not cancelled & {i.id for i in rows}


async def test_a_failed_opener_opens_later_sequentially(env: Env) -> None:
  await create(env)
  llm = OpeningsLLM(delays={A: 0.05}, fail_once={B})

  await run(env, runner_for(env, llm, limit=4))

  assert (await env.debate()).status is DebateStatus.FINISHED
  rows = openings(await stored(env))
  assert [i.speaker_id for i in rows] == [A, C, D, B]
  assert [i.sequence for i in rows] == [1, 3, 4, 5]
  [failed] = [
    e
    for e in env.bus.of_type('intervention.cancelled')
    if e.payload['reason'] == 'execution_failed'
  ]
  started = {
    e.intervention_id: e.payload['party_id']
    for e in env.bus.of_type('intervention.started')
  }
  assert started[failed.intervention_id] == B


async def test_a_moderator_question_still_goes_first(env: Env) -> None:
  await create(env, max_interventions_per_round=6)
  gate = asyncio.Event()
  llm = OpeningsLLM(gate=gate)
  runner = runner_for(env, llm, limit=4)
  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, lambda e: e.type == 'intervention.token')
  assert await runner.pause('d1') is True
  await runner.wait('d1')
  await runner.moderate('d1', ask(f'¿Qué propone {D}?', to=D))
  gate.set()

  await runner.resume('d1')
  await asyncio.wait_for(runner.wait('d1'), 30)

  paused = max(
    i
    for i, e in enumerate(env.bus.events)
    if e.type == 'debate.status' and e.payload['status'] == 'paused'
  )
  after = [
    e.payload
    for e in env.bus.events[paused:]
    if e.type == 'intervention.started'
  ]
  assert (after[0]['party_id'], after[0]['reason']) == (D, 'moderator_priority')
  rows = turns(await stored(env))
  assert rows[0].speaker_id == D
  assert [i.speaker_id for i in openings(rows)] == [A, B, C]


async def test_sequential_openings_when_disabled(env: Env) -> None:
  await create(env, parallel_openings=False)
  llm = OpeningsLLM(delays={A: 0.02})

  await run(env, runner_for(env, llm, limit=4))

  assert llm.peak == 1
  kinds = [
    e.type
    for e in events(env, 'intervention.started', 'intervention.completed')
  ]
  # Each turn completes before the next starts.
  assert kinds[:8] == ['intervention.started', 'intervention.completed'] * 4
  rows = openings(await stored(env))
  assert [i.speaker_id for i in rows] == [A, B, C, D]


async def test_a_full_fake_debate_with_parallel_openings_finishes(
  env: Env,
) -> None:
  await env.create(
    rounds=2, max_interventions_per_round=6, max_words_per_intervention=30
  )
  runner = env.runner(fake_llm())

  await runner.start('d1')
  await asyncio.wait_for(runner.wait('d1'), 60)

  assert (await env.debate()).status is DebateStatus.FINISHED
  rows = await stored(env)
  assert [i.sequence for i in rows] == list(range(1, len(rows) + 1))
  assert [i.speaker_id for i in openings(rows)] == list(PARTY_IDS)
  assert len(env.bus.of_type('intervention.completed')) == len(rows)
  seqs = [e.seq for e in env.bus.events]
  assert seqs == sorted(set(seqs))
