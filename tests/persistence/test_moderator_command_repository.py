from datetime import UTC, datetime

import aiosqlite
import pytest

from agora.debate.commands import CommandRecord, PendingCommand
from agora.debate.errors import DuplicateCommandError
from agora.debate.models import Debate, DebateStatus
from agora.debate.ports import ModeratorCommandRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from agora.persistence.sqlite.transaction import transaction
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties

AT = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 18, 10, 5, tzinfo=UTC)


@pytest.fixture
async def repository(
  conn: aiosqlite.Connection,
) -> SqliteModeratorCommandRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  await SqliteDebateRepository(conn).add(
    Debate(id='d1', topic='Tema', party_ids=('pfn', 'ufs'))
  )
  return SqliteModeratorCommandRepository(conn)


def record(command_id: str = 'c-1', **overrides: object) -> CommandRecord:
  data: dict[str, object] = {
    'debate_id': 'd1',
    'command_id': command_id,
    'type': 'stop',
    'payload': {'nota': 'ñ'},
    'status': 'rejected',
    'code': 'not_running',
    'message': 'El debate no está en marcha.',
    'created_at': AT,
    'settled_at': AT,
  }
  data.update(overrides)
  return CommandRecord.model_validate(data)


def test_implements_port(
  repository: SqliteModeratorCommandRepository,
) -> None:
  port: ModeratorCommandRepository = repository
  assert port is repository


async def test_round_trips_a_settled_command(
  repository: SqliteModeratorCommandRepository,
) -> None:
  stored = record()
  await repository.add(stored)

  assert await repository.get('d1', 'c-1') == stored
  assert await repository.get('d1', 'other') is None
  assert await repository.get('d2', 'c-1') is None


async def test_accepted_commands_have_no_code(
  repository: SqliteModeratorCommandRepository,
) -> None:
  stored = record(status='accepted', code=None, message=None, payload={})
  await repository.add(stored)

  assert await repository.get('d1', 'c-1') == stored


async def test_command_ids_are_unique_per_debate(
  repository: SqliteModeratorCommandRepository,
) -> None:
  await repository.add(record())

  with pytest.raises(DuplicateCommandError):
    await repository.add(record(type='start'))

  stored = await repository.get('d1', 'c-1')
  assert stored is not None
  assert stored.type == 'stop'


def pending(command_id: str = 'c-1') -> PendingCommand:
  return PendingCommand(
    debate_id='d1',
    command_id=command_id,
    type='pause',
    payload={'nota': 'ñ'},
    observed_status=DebateStatus.RUNNING,
    created_at=AT,
  )


async def test_a_pending_command_is_settled_once(
  repository: SqliteModeratorCommandRepository,
) -> None:
  await repository.insert_pending(pending())

  assert await repository.get('d1', 'c-1') is None
  assert await repository.pending('d1', 'c-1') == pending()
  assert await repository.pending_commands() == [pending()]
  with pytest.raises(DuplicateCommandError):
    await repository.insert_pending(pending())

  settled = record(type='pause', created_at=AT, settled_at=LATER)
  await repository.add(settled)

  assert await repository.get('d1', 'c-1') == settled
  assert await repository.pending('d1', 'c-1') is None
  assert await repository.pending_commands() == []
  with pytest.raises(DuplicateCommandError):
    await repository.add(record(type='pause', status='accepted', code=None))
  assert await repository.get('d1', 'c-1') == settled


async def test_save_writes_inside_the_callers_transaction(
  repository: SqliteModeratorCommandRepository,
  conn: aiosqlite.Connection,
) -> None:
  with pytest.raises(RuntimeError):
    async with transaction(conn):
      await repository.save(record())
      raise RuntimeError('effect failed')

  assert await repository.get('d1', 'c-1') is None
