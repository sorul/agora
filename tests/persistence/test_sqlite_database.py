from pathlib import Path

from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.migrations import MIGRATIONS


async def test_open_database_creates_parent_dir_and_sets_pragmas(
  tmp_path: Path,
) -> None:
  path = tmp_path / 'nested' / 'agora.db'

  conn = await open_database(path)
  try:
    async with conn.execute('PRAGMA foreign_keys') as cursor:
      foreign_keys = await cursor.fetchone()
    async with conn.execute('PRAGMA journal_mode') as cursor:
      journal_mode = await cursor.fetchone()
  finally:
    await conn.close()

  assert path.exists()
  assert foreign_keys == (1,)
  assert journal_mode == ('wal',)


async def test_migrations_are_idempotent(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      version = await cursor.fetchone()
    async with conn.execute(
      "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ) as cursor:
      tables = [row[0] for row in await cursor.fetchall()]
  finally:
    await conn.close()

  assert version == (len(MIGRATIONS),)
  assert tables == [
    'app_settings',
    'budget_changes',
    'challenges',
    'claim_evidence',
    'claim_external_evidence',
    'claim_extraction_cache',
    'claims',
    'cost_records',
    'debate_event_sequences',
    'debate_participants',
    'debate_trace_events',
    'debates',
    'directed_questions',
    'documents',
    'external_searches',
    'external_sources',
    'intervention_citations',
    'intervention_corrections',
    'intervention_external_citations',
    'interventions',
    'memory_summaries',
    'moderator_commands',
    'parties',
    'repetition_flags',
    'retrieval_logs',
    'round_verifications',
    'rounds',
    'spokespersons',
    'sqlite_sequence',
    'verification_attempts',
    'verification_cache',
  ]
