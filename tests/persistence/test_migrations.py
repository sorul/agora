import json
from pathlib import Path

from agora.debate.models import DebateStatus
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.migrations import MIGRATIONS

V1_CONFIG = {
  'rounds': 2,
  'max_interventions_per_round': 6,
  'max_intervention_tokens': 400,
  'parallel_openings': True,
  'web_search_enabled': False,
  'memory_recent_interventions': 10,
  'memory_summary_enabled': True,
  'max_cost_eur': '0.5',
}


async def test_upgrades_v1_debates_to_v2(tmp_path: Path) -> None:
  path = tmp_path / 'agora.db'
  conn = await open_database(path)
  await conn.executescript(
    f'BEGIN;\n{MIGRATIONS[0]}\nPRAGMA user_version = 1;\nCOMMIT;'
  )
  await conn.execute(
    'INSERT INTO debates (id, topic, party_ids, config, status, created_at)'
    ' VALUES (?, ?, ?, ?, ?, ?)',
    (
      'legacy',
      'Vivienda',
      json.dumps(['b', 'a']),
      json.dumps(V1_CONFIG),
      'created',
      '2026-06-01T10:00:00+00:00',
    ),
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    debate = await SqliteDebateRepository(conn).get('legacy')
    async with conn.execute('PRAGMA user_version') as cursor:
      version = await cursor.fetchone()
    async with conn.execute('SELECT config FROM debates') as cursor:
      row = await cursor.fetchone()
  finally:
    await conn.close()

  assert version == (len(MIGRATIONS),)
  assert debate is not None
  assert debate.party_ids == ('b', 'a')
  assert debate.status is DebateStatus.CREATED
  assert debate.status_reason is None
  assert debate.config.rounds == 2
  assert debate.config.max_interventions_per_round == 6
  assert debate.config.max_words_per_intervention == 250
  assert str(debate.config.max_cost_eur) == '0.5'
  assert row is not None
  assert 'max_intervention_tokens' not in json.loads(row[0])


async def test_v2_creates_feature_tables(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    async with conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ) as cursor:
      tables = [row[0] for row in await cursor.fetchall()]
    async with conn.execute('PRAGMA table_info(debates)') as cursor:
      columns = [row[1] for row in await cursor.fetchall()]
  finally:
    await conn.close()

  assert {
    'parties',
    'spokespersons',
    'debate_participants',
    'rounds',
    'cost_records',
  } <= set(tables)
  assert 'party_ids' not in columns
  assert 'status_reason' in columns
