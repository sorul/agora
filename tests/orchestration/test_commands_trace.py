"""`moderator_command` and `topic_changed` trace events (brief §10):
recorded once per settled command, never for a replayed command id, and
never able to fail a command."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from agora.config import Settings
from agora.debate.commands import CommandRecord, ModeratorCommand
from agora.debate.models import Debate, DebateConfig
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.observability.trace import TraceEvent, TraceStore
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.event_bus import EventBus
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import load_personas, seed_personas

PARTY_IDS = tuple(p.party.id for p in load_personas())[:2]

OpenTrace = Callable[[], Awaitable[TraceStore]]


async def _broken_store() -> TraceStore:
  raise RuntimeError('trace store down')


def _settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None, data_dir=tmp_path, fake_stream_delay_seconds=0.001
  )


async def _seed(settings: Settings) -> None:
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    await SqliteDebateRepository(conn).add(
      Debate(
        id='d1',
        topic='Tema',
        party_ids=PARTY_IDS,
        config=DebateConfig(max_words_per_intervention=20),
      )
    )
  finally:
    await conn.close()


async def _service(
  tmp_path: Path, open_trace: OpenTrace | None = None
) -> AsyncIterator[ModeratorCommandService]:
  settings = _settings(tmp_path)
  await _seed(settings)
  async with open_checkpointer(settings.checkpoints_path) as saver:
    runner = DebateRunner(
      settings=settings,
      inner_llm=FakeLLM(
        responder=SpanishDebateResponder(), chunk_delay_seconds=0.001
      ),
      sink=EventBus(),
      checkpointer=saver,
      open_trace=open_trace,
    )
    yield ModeratorCommandService(
      runner=runner,
      connect=lambda: open_database(settings.database_path),
    )
    await runner.shutdown()


@pytest.fixture
async def service(tmp_path: Path) -> AsyncIterator[ModeratorCommandService]:
  async for item in _service(tmp_path):
    yield item


@pytest.fixture
async def untraced(tmp_path: Path) -> AsyncIterator[ModeratorCommandService]:
  async for item in _service(tmp_path, _broken_store):
    yield item


async def events(
  service: ModeratorCommandService, tmp_path: Path, kind: str
) -> list[TraceEvent]:
  await service.flush_traces()
  conn = await open_database(tmp_path / 'agora.db')
  try:
    stored = await SqliteTraceRepository(conn).list_for_debate('d1')
  finally:
    await conn.close()
  return [e for e in stored if e.kind == kind]


def command(
  type_: Any, command_id: str | None, **payload: Any
) -> ModeratorCommand:
  return ModeratorCommand(type=type_, command_id=command_id, payload=payload)


async def test_every_command_type_records_one_event_with_its_outcome(
  service: ModeratorCommandService, tmp_path: Path
) -> None:
  sent = [
    command('start', 'c-start'),
    command('pause', 'c-pause'),
    command('set_budget', 'c-budget', max_cost_eur=2),
    command(
      'moderator_message',
      'c-question',
      text='¿Cuánto costaría?',
      addressed_to=PARTY_IDS[1],
      message_kind='question',
    ),
    command('moderator_message', 'c-note', text='Seguimos.'),
    command('change_topic', 'c-topic', topic='Vivienda'),
    command('end_round', 'c-end'),
    command('retry_verification', 'c-retry'),
    command('skip_verification', 'c-skip'),
    command('resume', 'c-resume'),
    command('stop', 'c-stop'),
    command('stop', 'c-stop-again'),
  ]
  outcomes: list[CommandRecord] = []
  for item in sent:
    outcomes.append(await service.handle('d1', item))

  traced = await events(service, tmp_path, 'moderator_command')

  by_id = {e.payload['command_id']: e for e in traced}
  assert len(traced) == len(sent) == len(by_id)
  for outcome in outcomes:
    event = by_id[outcome.command_id]
    assert event.debate_id == 'd1'
    assert event.agent_id == 'moderator'
    assert event.payload['type'] == outcome.type
    assert event.payload['outcome'] == outcome.status
    assert event.payload['code'] == outcome.code
  assert by_id['c-stop-again'].payload['outcome'] == 'rejected'
  assert by_id['c-stop-again'].payload['code'] == 'not_running'
  for key in ('c-question', 'c-note', 'c-topic'):
    assert by_id[key].payload['outcome'] == 'accepted'
    assert by_id[key].intervention_id is not None
    assert by_id[key].round_number is not None
  question = by_id['c-question'].payload
  assert question['message_kind'] == 'question'
  assert question['addressed_to'] == PARTY_IDS[1]
  # Never the moderator's text.
  assert all('¿Cuánto costaría?' not in str(e.payload) for e in traced)


async def test_a_retried_command_id_records_no_duplicate(
  service: ModeratorCommandService, tmp_path: Path
) -> None:
  first = await service.handle('d1', command('start', 'same'))
  again = await service.handle('d1', command('start', 'same'))
  await service.handle('d1', command('stop', 'halt'))

  assert first == again
  traced = await events(service, tmp_path, 'moderator_command')
  assert [e.payload['command_id'] for e in traced] == ['same', 'halt']


async def test_a_rejected_command_records_its_reason(
  service: ModeratorCommandService, tmp_path: Path
) -> None:
  outcome = await service.handle('d1', command('retry_verification', 'r'))

  assert outcome.status == 'rejected'
  (event,) = await events(service, tmp_path, 'moderator_command')
  assert event.payload['outcome'] == 'rejected'
  assert event.payload['code'] == 'not_awaiting_verification'


async def test_a_command_without_id_is_traced_too(
  service: ModeratorCommandService, tmp_path: Path
) -> None:
  await service.handle('d1', command('retry_verification', None))

  (event,) = await events(service, tmp_path, 'moderator_command')
  assert event.payload['command_id'] is None
  assert event.payload['type'] == 'retry_verification'


async def test_a_topic_change_records_topic_changed(
  service: ModeratorCommandService, tmp_path: Path
) -> None:
  topic = 'Vivienda ' + 'x' * 600
  await service.handle('d1', command('start', 's'))
  await service.handle('d1', command('pause', 'p'))
  await service.handle('d1', command('change_topic', 't1', topic=topic))
  await service.handle('d1', command('change_topic', 't1', topic=topic))

  # If the pause had not settled yet, the run applies the change itself
  # and schedules its trace a little later: wait for it, bounded.
  for _ in range(100):
    found = await events(service, tmp_path, 'topic_changed')
    if found:
      break
    await asyncio.sleep(0.05)
  (event,) = found
  (traced,) = [
    e
    for e in await events(service, tmp_path, 'moderator_command')
    if e.payload['command_id'] == 't1'
  ]
  assert event.intervention_id is not None
  assert event.intervention_id == traced.intervention_id
  assert event.agent_id == 'moderator'
  assert event.payload['command_id'] == 't1'
  assert event.payload['dropped_challenges'] == 0
  assert event.payload['topic_chars'] == len(topic)
  # Bounded by the trace payload limits.
  assert event.payload['topic'].startswith('Vivienda ')
  assert len(event.payload['topic']) < len(topic)


async def test_a_failing_trace_never_fails_a_command(
  untraced: ModeratorCommandService,
) -> None:
  outcomes = [
    await untraced.handle('d1', command('start', 's')),
    await untraced.handle('d1', command('pause', 'p')),
    await untraced.handle('d1', command('change_topic', 't', topic='Agua')),
    await untraced.handle('d1', command('stop', 'x')),
  ]

  assert [o.status for o in outcomes] == ['accepted'] * 4
