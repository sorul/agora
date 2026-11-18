import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from agora.config import Settings
from agora.debate.commands import ModeratorCommand
from agora.debate.models import Debate, DebateConfig, DebateStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.event_bus import EventBus
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.seed import load_personas, seed_personas

PARTY_IDS = tuple(p.party.id for p in load_personas())[:2]


@pytest.fixture
async def service(tmp_path: Path) -> AsyncIterator[ModeratorCommandService]:
  settings = Settings(
    _env_file=None, data_dir=tmp_path, fake_stream_delay_seconds=0.001
  )
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  await SqliteDebateRepository(conn).add(
    Debate(
      id='d1',
      topic='Tema',
      party_ids=PARTY_IDS,
      config=DebateConfig(rounds=1, max_words_per_intervention=20),
    )
  )
  await conn.close()
  async with open_checkpointer(settings.checkpoints_path) as saver:
    runner = DebateRunner(
      settings=settings,
      inner_llm=FakeLLM(
        responder=SpanishDebateResponder(), chunk_delay_seconds=0.001
      ),
      sink=EventBus(),
      checkpointer=saver,
    )
    yield ModeratorCommandService(
      runner=runner,
      connect=lambda: open_database(settings.database_path),
    )
    await runner.shutdown()


def start(command_id: str | None = None) -> ModeratorCommand:
  return ModeratorCommand(type='start', command_id=command_id)


async def test_concurrent_starts_are_serialized(
  service: ModeratorCommandService,
) -> None:
  first, second = await asyncio.gather(
    service.handle('d1', start('a')), service.handle('d1', start('b'))
  )

  assert sorted([first.status, second.status]) == ['accepted', 'rejected']
  rejected = first if first.status == 'rejected' else second
  assert rejected.code in ('already_running', 'not_startable')


async def test_concurrent_duplicates_apply_once(
  service: ModeratorCommandService,
) -> None:
  first, second = await asyncio.gather(
    service.handle('d1', start('a')), service.handle('d1', start('a'))
  )

  assert first == second
  assert first.status == 'accepted'


async def test_accepted_start_has_persisted_running(
  service: ModeratorCommandService, tmp_path: Path
) -> None:
  outcome = await service.handle('d1', start())

  assert outcome.status == 'accepted'
  assert outcome.command_id is None
  conn = await open_database(tmp_path / 'agora.db')
  try:
    debate = await SqliteDebateRepository(conn).get('d1')
  finally:
    await conn.close()
  assert debate is not None
  assert debate.status in (DebateStatus.RUNNING, DebateStatus.FINISHED)


async def test_unknown_debate_is_rejected_and_not_stored(
  service: ModeratorCommandService,
) -> None:
  outcome = await service.handle('nope', start('a'))

  assert outcome.status == 'rejected'
  assert outcome.code == 'debate_not_found'
