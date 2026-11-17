from datetime import UTC, datetime
from decimal import Decimal

import aiosqlite
import pytest

from agora.debate.errors import DebateNotFoundError
from agora.debate.models import Debate, DebateConfig
from agora.knowledge.models import RetrievalLogEntry, content_hash
from agora.knowledge.ports import RetrievalLogRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.retrieval_log_repository import (
  SqliteRetrievalLogRepository,
)
from tests.persistence.conftest import DEFAULT_PARTIES, seed_parties


@pytest.fixture
async def repository(
  conn: aiosqlite.Connection,
) -> SqliteRetrievalLogRepository:
  await seed_parties(conn, *DEFAULT_PARTIES)
  await SqliteDebateRepository(conn).add(
    Debate(
      id='debate-1',
      topic='Vivienda',
      party_ids=('pfn', 'ufs'),
      config=DebateConfig(max_cost_eur=Decimal('0.5')),
    )
  )
  return SqliteRetrievalLogRepository(conn)


def make_entry(agent_id: str, **overrides: object) -> RetrievalLogEntry:
  query = f'consulta de {agent_id}'
  data: dict[str, object] = {
    'debate_id': 'debate-1',
    'round_number': 1,
    'agent_id': agent_id,
    'query_sha256': content_hash(query.encode()),
    'query_length': len(query),
    'result_count': 2,
    'top_score': 0.82,
    'chunk_ids': ('doc-a:0000', 'doc-b:0003'),
    'latency_ms': 12.5,
    'created_at': datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
  }
  data.update(overrides)
  return RetrievalLogEntry.model_validate(data)


def test_implements_port(repository: SqliteRetrievalLogRepository) -> None:
  port: RetrievalLogRepository = repository

  assert port is repository


async def test_appends_and_lists_in_order(
  repository: SqliteRetrievalLogRepository,
) -> None:
  first = make_entry('pfn')
  empty = make_entry('ufs', result_count=0, top_score=None, chunk_ids=())

  await repository.append(first)
  await repository.append(empty)

  assert await repository.list_for_debate('debate-1') == [first, empty]
  assert await repository.list_for_debate('other') == []


async def test_stores_no_query_or_passage_text(
  repository: SqliteRetrievalLogRepository, conn: aiosqlite.Connection
) -> None:
  await repository.append(make_entry('pfn'))

  async with conn.execute('SELECT * FROM retrieval_logs') as cursor:
    [row] = await cursor.fetchall()

  assert not any('consulta' in str(value) for value in row)


async def test_unknown_debate_is_rejected(
  repository: SqliteRetrievalLogRepository,
) -> None:
  with pytest.raises(DebateNotFoundError):
    await repository.append(make_entry('pfn', debate_id='missing'))
