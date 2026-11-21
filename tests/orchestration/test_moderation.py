"""Moderator messages and topic changes on debate runs (FakeLLM, SQLite
under `tmp_path`): persisted as moderator rows, directing the next turn,
cutting the turn in progress, and changing the topic of later turns."""

import asyncio
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pytest

from agora.billing.models import CostRecord
from agora.debate.commands import ModeratorCommand
from agora.debate.errors import ModeratorInputRejectedError
from agora.debate.models import (
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.debate.moderation import (
  ModeratorInput,
  parse_moderator_message,
  parse_topic_change,
)
from agora.knowledge.retrieval import RetrievalService
from agora.llm.fake import FakeLLM
from agora.llm.ports import LLMRequest
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.coordinator.state import per_agent_cap
from agora.orchestration.events import DebateEvent
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.personas.seed import load_personas
from tests.orchestration import test_runner
from tests.orchestration.test_pause_resume import (
  GatedBus,
  start_and_pause_mid_stream,
  until,
)
from tests.orchestration.test_runner import PARTY_IDS, Env, fake_llm

env = test_runner.env

NEW_TOPIC = '¿Cómo reducir el paro juvenil?'


def ask(text: str, to: str | None = None, **payload: Any) -> ModeratorInput:
  if to is not None:
    payload['addressed_to'] = to
  return parse_moderator_message({'text': text, **payload})


async def stored(env: Env) -> list[Intervention]:
  return await SqliteDebateRepository(env.conn).list_interventions('d1')


def turns(rows: list[Intervention]) -> list[Intervention]:
  return [i for i in rows if i.is_party_turn]


def moderator_rows(rows: list[Intervention]) -> list[Intervention]:
  return [i for i in rows if not i.is_party_turn]


def prompt(request: LLMRequest) -> str:
  return '\n\n'.join(m.content for m in request.messages)


def statuses(env: Env) -> list[str]:
  return [e.payload['status'] for e in env.bus.of_type('debate.status')]


def started(env: Env) -> list[dict[str, Any]]:
  return [e.payload for e in env.bus.of_type('intervention.started')]


def assert_unique_turns(
  rows: list[Intervention], *, max_per_round: int
) -> None:
  sequences = [i.sequence for i in rows]
  assert sequences == sorted(set(sequences))
  party = turns(rows)
  assert len({i.id for i in party}) == len(party)
  for number in {i.round_number for i in party}:
    in_round = [i for i in party if i.round_number == number]
    assert len(in_round) <= max_per_round
    counts = Counter(i.speaker_id for i in in_round)
    assert max(counts.values()) <= per_agent_cap(max_per_round, len(PARTY_IDS))


def service(env: Env, runner: DebateRunner) -> ModeratorCommandService:
  return ModeratorCommandService(
    runner=runner, connect=lambda: open_database(env.settings.database_path)
  )


async def test_message_to_all_while_paused_is_persisted_only(env: Env) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  llm = fake_llm(delay=0.005)
  runner = env.runner(llm)
  await start_and_pause_mid_stream(env, runner)
  before = await stored(env)
  status_events = len(statuses(env))

  row = await runner.moderate('d1', ask('¿Qué harían con el alquiler?'))

  debate = await env.debate()
  assert debate.status is DebateStatus.PAUSED
  assert len(statuses(env)) == status_events
  assert not runner.is_running('d1')
  assert row.kind is InterventionKind.MODERATOR
  assert row.speaker_id == 'moderator'
  assert row.addressed_to == ()
  assert row.message_kind == 'question'
  assert row.sequence == before[-1].sequence + 1
  assert row.round_number == 1
  rows = await stored(env)
  assert rows[:-1] == before
  assert rows[-1].id == row.id
  [announced] = [
    e
    for e in env.bus.of_type('intervention.completed')
    if e.intervention_id == row.id
  ]
  assert announced.payload['intervention']['kind'] == 'moderator'
  assert rows[-1].event_seq == announced.seq

  requests = len(llm.requests)
  await runner.resume('d1')
  await runner.wait('d1')

  assert (await env.debate()).status is DebateStatus.FINISHED
  first = prompt(llm.requests[requests])
  assert 'Mensajes del moderador' in first
  assert (
    'Pregunta para todos los participantes: «¿Qué harían con el alquiler?»'
    in first
  )
  # A message to every party directs no turn.
  assert all(s['reason'] != 'moderator_priority' for s in started(env))


async def test_directed_question_is_answered_next_then_dynamic(
  env: Env,
) -> None:
  await env.create(rounds=2, max_interventions_per_round=4)
  llm = fake_llm(delay=0.005)
  runner = env.runner(llm)
  await start_and_pause_mid_stream(env, runner, completed=2)
  before = turns(await stored(env))
  # The latest speaker: only a directive lets it speak twice in a row.
  target = before[-1].speaker_id
  requests = len(llm.requests)
  turns_before = len(started(env))

  await runner.moderate('d1', ask('¿Cómo lo financiaría?', target))
  await runner.resume('d1')
  await runner.wait('d1')

  after = await stored(env)
  assert (await env.debate()).status is DebateStatus.FINISHED
  resumed = started(env)[turns_before:]
  assert resumed[0]['party_id'] == target
  assert resumed[0]['reason'] == 'moderator_priority'
  assert resumed[0]['kind'] == 'reply'
  # The directive clears once answered: dynamic coordination resumes.
  assert [s['reason'] for s in resumed].count('moderator_priority') == 1
  answer = prompt(llm.requests[requests])
  assert 'El moderador se ha dirigido a ti con una pregunta' in answer
  assert 'Pregunta dirigida a ti: «¿Cómo lo financiaría?»' in answer
  later = prompt(llm.requests[requests + 1])
  assert 'El moderador se ha dirigido a ti' not in later
  assert_unique_turns(after, max_per_round=4)


async def test_invalid_recipients_and_references_are_rejected(
  env: Env,
) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)
  before = await stored(env)
  outsider = load_personas()[-1].party.id
  assert outsider not in PARTY_IDS
  commands = service(env, runner)

  results = [
    await commands.handle(
      'd1',
      ModeratorCommand(
        type='moderator_message', command_id=f'c{n}', payload=payload
      ),
    )
    for n, payload in enumerate(
      (
        {'text': 'Hola', 'addressed_to': 'nadie'},
        {'text': 'Hola', 'addressed_to': outsider},
        {'text': 'Hola', 'refers_to_intervention_id': 'nope'},
        {'text': '  '},
      )
    )
  ]

  assert [r.code for r in results] == [
    'invalid_recipient',
    'invalid_recipient',
    'invalid_reference',
    'invalid_payload',
  ]
  assert all(r.status == 'rejected' and r.message for r in results)
  assert results[3].message == 'El mensaje del moderador no puede estar vacío.'
  assert await stored(env) == before
  assert (await env.debate()).status is DebateStatus.PAUSED


async def test_message_mid_generation_cuts_the_turn_and_continues(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=4
  )
  llm = fake_llm(delay=0.005)
  runner = env.runner(llm)
  done = 0

  def streaming(event: DebateEvent) -> bool:
    nonlocal done
    done += event.type == 'intervention.completed'
    return done >= 1 and event.type == 'intervention.token'

  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, streaming)
  first = turns(await stored(env))
  target = first[0].speaker_id

  row = await runner.moderate('d1', ask('¿Y los jóvenes?', target))

  # Acknowledged once persisted and relaunched: still running.
  assert runner.is_running('d1')
  await runner.wait('d1')
  after = await stored(env)
  [cancelled] = env.bus.of_type('intervention.cancelled')
  assert cancelled.payload == {'reason': 'moderator_message'}
  assert cancelled.intervention_id not in {i.id for i in after}
  assert row in [i.model_copy(update={'event_seq': None}) for i in after]
  assert row.sequence == first[-1].sequence + 1
  costs: list[CostRecord] = await SqliteCostRepository(
    env.conn
  ).list_for_debate('d1')
  [cut] = [c for c in costs if c.intervention_id == cancelled.intervention_id]
  assert cut.accounting_status == 'incomplete'
  assert (await env.debate()).status is DebateStatus.FINISHED
  assert 'pausing' not in statuses(env)
  assert 'paused' not in statuses(env)
  assert_unique_turns(after, max_per_round=4)
  # The addressed party answers right after the message.
  following = [i for i in after if i.sequence > row.sequence]
  assert following[0].speaker_id == target
  assert len(turns(after)) == 4


async def test_message_between_rounds_cancels_nothing(env: Env) -> None:
  env.bus = GatedBus('round.verified')
  await env.create(rounds=2, max_interventions_per_round=4)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await asyncio.wait_for(env.bus.reached.wait(), 30)
  target = PARTY_IDS[1]

  # The run waits inside its round verification: no turn in progress.
  row = await runner.moderate('d1', ask('¿Y usted?', target))
  env.bus.release.set()
  await runner.wait('d1')

  assert env.bus.of_type('intervention.cancelled') == []
  assert (await env.debate()).status is DebateStatus.FINISHED
  after = await stored(env)
  assert_unique_turns(after, max_per_round=4)
  second = [i for i in turns(after) if i.round_number == 2]
  assert second[0].speaker_id == target
  assert second[0].sequence > row.sequence
  reasons = [s['reason'] for s in started(env)]
  assert reasons.count('moderator_priority') == 1


async def test_moderator_messages_count_against_no_cap(env: Env) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)

  for n in range(3):
    await runner.moderate('d1', ask(f'Pregunta {n}'))
  await runner.resume('d1')
  await runner.wait('d1')

  after = await stored(env)
  assert len(moderator_rows(after)) == 3
  # The round still ends at four party turns, as without messages.
  assert len(turns(after)) == 4
  assert {i.speaker_id for i in turns(after)} == set(PARTY_IDS)


async def test_duplicate_and_stale_messages_apply_once(env: Env) -> None:
  await env.create(rounds=1, max_interventions_per_round=4)
  runner = env.runner(fake_llm(delay=0.005))
  await start_and_pause_mid_stream(env, runner)
  commands = service(env, runner)
  command = ModeratorCommand(
    type='moderator_message', command_id='m1', payload={'text': 'Hola'}
  )

  first, second = await asyncio.gather(
    commands.handle('d1', command), commands.handle('d1', command)
  )
  stale = await commands.handle(
    'd1',
    ModeratorCommand(
      type='change_topic',
      command_id='t1',
      payload={'topic': NEW_TOPIC},
      expected_status=DebateStatus.RUNNING,
    ),
  )

  assert first == second
  assert first.status == 'accepted'
  assert stale.code == 'stale_command'
  rows = moderator_rows(await stored(env))
  assert [(i.kind, i.content) for i in rows] == [
    (InterventionKind.MODERATOR, 'Hola')
  ]


async def test_created_and_finished_debates_reject_moderator_input(
  env: Env,
) -> None:
  await env.create(rounds=1, max_interventions_per_round=2)
  runner = env.runner(fake_llm())

  async def rejected() -> None:
    for entry in (ask('Hola'), parse_topic_change({'topic': NEW_TOPIC})):
      with pytest.raises(ModeratorInputRejectedError) as raised:
        await runner.moderate('d1', entry)
      assert raised.value.code == 'not_running'

  await rejected()
  await runner.start('d1')
  await runner.wait('d1')
  assert (await env.debate()).status is DebateStatus.FINISHED
  await rejected()

  assert moderator_rows(await stored(env)) == []


@dataclass
class RecordingRetrieval:
  """A retrieval service that records queries and finds nothing (the
  failure means "no evidence" for that turn)."""

  queries: list[str] = field(default_factory=list)

  async def search(self, query: str) -> Any:
    self.queries.append(query)
    raise RuntimeError('no index in this test')

  async def search_for_party(self, query: str, party_id: str) -> Any:
    return await self.search(query)

  async def provider(self) -> RetrievalService:
    return self  # type: ignore[return-value]


def documentary_runner(
  env: Env, llm: FakeLLM, retrieval: RecordingRetrieval
) -> DebateRunner:
  return DebateRunner(
    settings=env.settings,
    inner_llm=llm,
    sink=env.bus,
    checkpointer=env.saver,
    retrieval_provider=retrieval.provider,
  )


async def test_topic_change_steers_retrieval_and_prompts(env: Env) -> None:
  await env.create(
    rounds=1,
    max_interventions_per_round=4,
    grounding_mode='documentary',
    fact_check_enabled=False,
  )
  initial = (await env.debate()).topic
  llm = fake_llm(delay=0.005)
  retrieval = RecordingRetrieval()
  runner = documentary_runner(env, llm, retrieval)
  await start_and_pause_mid_stream(env, runner)
  queries = len(retrieval.queries)
  requests = len(llm.requests)

  row = await runner.moderate('d1', parse_topic_change({'topic': NEW_TOPIC}))
  await runner.resume('d1')
  await runner.wait('d1')

  assert row.kind is InterventionKind.TOPIC_CHANGE
  assert row.content == NEW_TOPIC
  assert all(initial in q for q in retrieval.queries[:queries])
  later = retrieval.queries[queries:]
  assert later
  # The first query after the change is the new topic alone.
  assert later[0] == NEW_TOPIC
  assert all(q.startswith(NEW_TOPIC) and initial not in q for q in later)
  text = prompt(llm.requests[requests])
  assert f'Tema actual del debate (fijado por el moderador): {NEW_TOPIC}' in (
    text
  )
  assert f'Tema anterior: «{initial}»' in text
  assert 'Pregunta inicial del debate' not in text
  assert (await env.debate()).status is DebateStatus.FINISHED


async def test_topic_change_while_streaming_applies_from_the_next_turn(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=4
  )
  llm = fake_llm(delay=0.005)
  runner = env.runner(llm)
  done = 0

  def streaming(event: DebateEvent) -> bool:
    nonlocal done
    done += event.type == 'intervention.completed'
    return done >= 1 and event.type == 'intervention.token'

  async with env.bus.subscribe('d1') as subscription:
    await runner.start('d1')
    await until(subscription, streaming)
    live = runner.live('d1')
    assert live is not None
    row = await runner.moderate('d1', parse_topic_change({'topic': NEW_TOPIC}))
  await runner.wait('d1')

  after = await stored(env)
  assert env.bus.of_type('intervention.cancelled') == []
  assert (await env.debate()).status is DebateStatus.FINISHED
  # Placed after the turn in progress, which keeps its sequence.
  [in_flight] = [i for i in after if i.id == live.intervention_id]
  assert row.sequence == in_flight.sequence + 1
  assert_unique_turns(after, max_per_round=4)
  assert len(turns(after)) == 4
  topics = [
    'Tema actual del debate (fijado por el moderador)' in prompt(r)
    for r in llm.requests
  ]
  assert topics == [False, False, True, True]
