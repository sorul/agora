import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import aiosqlite
import pytest

from agora.debate.models import DebateStatus
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.persona_repository import (
  SqlitePersonaRepository,
)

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
  # The retired round limits in the stored config are ignored.
  assert 'rounds' not in debate.config.model_dump()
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


async def test_v3_maps_legacy_cost_rows_to_statuses(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:2], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    "INSERT INTO parties VALUES ('pfn', 'P', 'PFN', 'd', 1), "
    "('ufs', 'U', 'UFS', 'd', 1)"
  )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00')"
  )
  for estimated, cost in ((0, '0.1'), (1, '0.2')):
    await conn.execute(
      'INSERT INTO cost_records (debate_id, agent_id, round_number,'
      ' intervention_id, purpose, model, prompt_tokens, completion_tokens,'
      ' cost_eur, estimated, pricing_source, created_at)'
      " VALUES ('d1', 'pfn', 1, NULL, 'intervention', 'm', 1, 2, ?, ?,"
      " 'settings', '2026-06-01T10:00:00+00:00')",
      (cost, estimated),
    )
  await conn.commit()

  try:
    await apply_migrations(conn)
    costs = SqliteCostRepository(conn)
    records = await costs.list_for_debate('d1')
    by_status = await costs.totals_by_status('d1')
  finally:
    await conn.close()

  assert [r.accounting_status for r in records] == ['actual', 'estimated']
  assert [r.estimated for r in records] == [False, True]
  assert [r.call_id for r in records] == ['legacy-1', 'legacy-2']
  assert by_status == {'actual': Decimal('0.1'), 'estimated': Decimal('0.2')}


async def test_v5_keeps_older_interventions_loadable(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:3], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00')"
  )
  await conn.execute(
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at)'
    " VALUES ('i1', 'd1', 1, 1, 'pfn', 'opening', 'Hola', '[]', '[]',"
    " '2026-06-01T10:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    [old] = await SqliteDebateRepository(conn).list_interventions('d1')
  finally:
    await conn.close()

  assert old.truncated is False
  assert old.event_seq is None


async def _columns(conn: aiosqlite.Connection, table: str) -> dict[str, str]:
  async with conn.execute(f'PRAGMA table_info({table})') as cursor:
    return {row[1]: row[2] for row in await cursor.fetchall()}


async def test_v6_adds_documents_citations_and_diagnostics(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    documents = await _columns(conn, 'documents')
    citations = await _columns(conn, 'intervention_citations')
    logs = await _columns(conn, 'retrieval_logs')
    interventions = await _columns(conn, 'interventions')
  finally:
    await conn.close()

  assert {'id', 'filename', 'content_hash', 'status', 'embedding_space'} <= (
    set(documents)
  )
  assert {'intervention_id', 'position', 'chunk_id', 'excerpt'} <= set(
    citations
  )
  assert {'query_sha256', 'query_length', 'chunk_ids'} <= set(logs)
  assert not {'query', 'query_text', 'passage_text'} & set(logs)
  assert {'evidence_status', 'invalid_citation_markers'} <= set(interventions)


async def test_v6_upgrades_v5_database(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:5], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00')"
  )
  await conn.execute(
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at)'
    " VALUES ('i1', 'd1', 1, 1, 'pfn', 'opening', 'Hola', '[]', '[]',"
    " '2026-06-01T10:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute(
      'SELECT evidence_status, invalid_citation_markers FROM interventions'
    ) as cursor:
      row = await cursor.fetchone()
    [old] = await SqliteDebateRepository(conn).list_interventions('d1')
    await conn.execute(
      'INSERT INTO intervention_citations (intervention_id, position,'
      " document_id, chunk_id, filename, excerpt) VALUES ('i1', 0,"
      " 'doc-gone', 'doc-gone:0000', 'borrado.pdf', 'x')"
    )
    await conn.execute("DELETE FROM interventions WHERE id = 'i1'")
    async with conn.execute(
      'SELECT count(*) FROM intervention_citations'
    ) as cursor:
      remaining = await cursor.fetchone()
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert row == (None, '[]')
  assert old.citations == ()
  assert remaining == (0,)


async def test_v7_adds_party_color_to_v6_database(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:6], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO parties (id, name, acronym, description, is_fictional)'
    " VALUES ('pfn', 'Partido Ficticio', 'PFN', '', 1)"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    legacy = await SqlitePersonaRepository(conn).get_party('pfn')
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert legacy is not None
  assert legacy.color is None
  assert legacy.catalog_order == 0


async def test_fresh_database_has_party_color_column(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA table_info(parties)') as cursor:
      columns = {row[1]: row for row in await cursor.fetchall()}
  finally:
    await conn.close()

  assert columns['color'][3] == 0  # nullable for legacy rows
  assert 'catalog_order' in columns


async def test_v11_keeps_historical_documents_and_claims_unknown(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:10], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO documents (id, filename, party_id, source_type, format,'
    ' content_hash, status, chunk_count, embedding_space, ingested_at,'
    " updated_at) VALUES ('doc-1', 'programa.pdf', NULL, 'reference',"
    f" 'pdf', '{'a' * 64}', 'indexed', 3, 'space',"
    " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    legacy = await SqliteDocumentRepository(conn).get('doc-1')
    columns = {}
    for table in ('claims', 'claim_evidence', 'verification_cache'):
      async with conn.execute(f'PRAGMA table_info({table})') as cursor:
        columns[table] = {row[1]: row for row in await cursor.fetchall()}
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert legacy is not None
  assert legacy.chunk_count == 3
  assert legacy.publication_date is None
  assert legacy.effective_date is None
  assert legacy.document_version is None
  assert legacy.source_title is None
  assert legacy.metadata_updated_at is None
  assert columns['claims']['flags'][4] == "'[]'"
  assert columns['claim_evidence']['publication_date'][3] == 0
  assert 'document_version' in columns['claim_evidence']
  assert 'flags' in columns['verification_cache']


async def test_v12_adds_moderator_commands_to_v11_database(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:11], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'paused', '2026-06-01T10:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute(
      'SELECT name FROM pragma_table_info(?)', ('moderator_commands',)
    ) as cursor:
      columns = {row[0] for row in await cursor.fetchall()}
    async with conn.execute(
      "SELECT status FROM debates WHERE id = 'd1'"
    ) as cursor:
      status = await cursor.fetchone()
    insert = (
      'INSERT INTO moderator_commands (debate_id, command_id, type,'
      ' payload, status, created_at, settled_at)'
      " VALUES ('d1', 'c1', 'stop', '{}', ?, 't', 't')"
    )
    await conn.execute(insert, ('accepted',))
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(insert, ('accepted',))
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(insert.replace("'c1'", "'c2'"), ('maybe',))
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert columns >= {
    'debate_id',
    'command_id',
    'type',
    'payload',
    'status',
    'code',
    'message',
    'created_at',
    'settled_at',
  }
  assert status == ('paused',)


async def test_v13_adds_moderator_columns_keeping_old_interventions(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:12], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'finished', '2026-06-01T10:00:00+00:00')"
  )
  await conn.execute(
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at)'
    " VALUES ('i1', 'd1', 1, 1, 'p1', 'opening', 'Hola', '[]', '[]',"
    " '2026-06-01T10:00:00+00:00')"
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    [old] = await SqliteDebateRepository(conn).list_interventions('d1')
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert old.content == 'Hola'
  assert old.message_kind is None
  assert old.refers_to_intervention_id is None
  assert old.is_party_turn


async def test_v14_adds_budget_changes_keeping_old_debates(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:13], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', ?, 'paused', '2026-06-01T10:00:00+00:00')",
    (json.dumps(V1_CONFIG),),
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute('PRAGMA table_info(budget_changes)') as cursor:
      columns = {row[1] for row in await cursor.fetchall()}
    async with conn.execute('SELECT COUNT(*) FROM budget_changes') as cursor:
      count = await cursor.fetchone()
    async with conn.execute("SELECT config FROM debates WHERE id = 'd1'") as c:
      config = await c.fetchone()
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert len(MIGRATIONS) >= 14
  assert columns == {
    'id',
    'debate_id',
    'previous_eur',
    'new_eur',
    'committed_eur',
    'command_id',
    'created_at',
  }
  assert count == (0,)
  assert config is not None
  assert json.loads(config[0]) == V1_CONFIG


async def test_v16_adds_pending_commands_keeping_settled_ones(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:15], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  await conn.execute(
    'INSERT INTO debates (id, topic, config, status, created_at)'
    " VALUES ('d1', 'Tema', '{}', 'paused', '2026-06-01T10:00:00+00:00')"
  )
  history = [
    ('d1', 'c1', 'pause', '{"a": "ñ"}', 'accepted', None, None, 't1', 't2'),
    ('d1', 'c2', 'stop', '{}', 'rejected', 'not_running', 'No.', 't3', 't4'),
  ]
  columns = (
    'debate_id, command_id, type, payload, status, code, message,'
    ' created_at, settled_at'
  )
  await conn.executemany(
    f'INSERT INTO moderator_commands ({columns})'
    ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
    history,
  )
  await conn.commit()

  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute(
      f'SELECT {columns} FROM moderator_commands ORDER BY command_id'
    ) as cursor:
      kept = await cursor.fetchall()
    pending = (
      f'INSERT INTO moderator_commands ({columns}, observed_status)'
      " VALUES ('d1', ?, 'start', '{}', ?, NULL, NULL, 't', 't', 'created')"
    )
    await conn.execute(pending, ('c3', 'pending'))
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(pending, ('c4', 'garbage'))
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(pending, ('c1', 'pending'))
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(pending.replace("'d1'", "'nope'"), ('c5', 'pending'))
    await conn.commit()
    await conn.execute("DELETE FROM debates WHERE id = 'd1'")
    async with conn.execute('SELECT COUNT(*) FROM moderator_commands') as cur:
      left = await cur.fetchone()
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert [tuple(row) for row in kept] == history
  assert left == (0,)


async def test_v19_adds_nullable_latency_to_v18_cost_rows(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[:18], start=1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.execute(
      'INSERT INTO debates (id, topic, config, status, created_at)'
      " VALUES ('d-1', 'Vivienda', '{}', 'finished',"
      " '2026-01-01T00:00:00+00:00')"
    )
    await conn.execute(
      'INSERT INTO cost_records (debate_id, agent_id, round_number, purpose,'
      ' model, prompt_tokens, completion_tokens, cost_eur, estimated,'
      ' pricing_source, created_at, call_id, accounting_status)'
      " VALUES ('d-1', 'pfn', 1, 'intervention', 'fake/debate', 3, 4,"
      " '0.1', 0, 'settings', '2026-01-01T00:00:00+00:00', 'c-1', 'actual')"
    )
    await conn.commit()
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    [legacy] = await SqliteCostRepository(conn).list_for_debate('d-1')
    [stats] = await SqliteCostRepository(conn).usage_stats('d-1')
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert len(MIGRATIONS) >= 19
  assert legacy.latency_ms is None
  assert legacy.usage.total_tokens == 7
  assert stats.avg_latency_ms is None
  assert stats.calls == 1


async def test_fresh_database_has_cost_latency_column(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA table_info(cost_records)') as cursor:
      columns = {row[1]: row[2] for row in await cursor.fetchall()}
  finally:
    await conn.close()

  assert columns['latency_ms'] == 'INTEGER'


async def test_v21_adds_memory_summaries_to_a_v20_database(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(MIGRATIONS[:20], start=1):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.execute(
      'INSERT INTO debates (id, topic, config, status, created_at)'
      " VALUES ('d-1', 'Vivienda', '{}', 'paused',"
      " '2026-01-01T00:00:00+00:00')"
    )
    await conn.commit()
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute('PRAGMA table_info(memory_summaries)') as cursor:
      columns = [row[1] for row in await cursor.fetchall()]
    async with conn.execute('SELECT COUNT(*) FROM debates') as cursor:
      debates = await cursor.fetchone()
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert len(MIGRATIONS) >= 21
  assert debates == (1,)
  assert columns == [
    'id',
    'debate_id',
    'version',
    'covers_through_intervention_id',
    'covers_through_sequence',
    'content',
    'chars',
    'status',
    'reason',
    'model',
    'llm_call_id',
    'created_at',
  ]


CITATION_SNAPSHOT_MIGRATION = 25


async def test_v25_snapshots_document_metadata_into_citations(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(
      MIGRATIONS[: CITATION_SNAPSHOT_MIGRATION - 1], start=1
    ):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.executescript(
      """
      INSERT INTO documents (id, filename, source_type, format,
        content_hash, status, ingested_at, updated_at, source_title,
        effective_date, publication_date, document_version)
        VALUES ('doc', 'ley.txt', 'law', 'txt', 'h', 'indexed', 't', 't',
        'Ley de Movilidad', '2026-03-01', '2026-02-01', 'v2');
      INSERT INTO debates (id, topic, config, status, created_at)
        VALUES ('d', 'T', '{}', 'stopped', '2026-01-01T00:00:00+00:00');
      INSERT INTO interventions (id, debate_id, round_number, sequence,
        speaker_id, kind, content, addressed_to, citations, created_at)
        VALUES ('i', 'd', 1, 1, 'pfn', 'opening', 'x', '[]', '[]', 't');
      INSERT INTO intervention_citations VALUES
        ('i', 0, 'doc', 'doc:0', 'ley.txt', 1, NULL, 'a'),
        ('i', 1, 'gone', 'gone:0', 'viejo.txt', NULL, NULL, 'b');
      """
    )

    await apply_migrations(conn)
    async with conn.execute(
      'SELECT document_id, source_title, effective_date, publication_date,'
      ' document_version FROM intervention_citations ORDER BY position'
    ) as cursor:
      rows = [tuple(r) for r in await cursor.fetchall()]
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
  finally:
    await conn.close()

  assert rows == [
    ('doc', 'Ley de Movilidad', '2026-03-01', '2026-02-01', 'v2'),
    ('gone', None, None, None, None),
  ]
  assert user_version == (len(MIGRATIONS),)
  assert len(MIGRATIONS) >= CITATION_SNAPSHOT_MIGRATION


APP_SETTINGS_MIGRATION = 26


async def test_v26_adds_app_settings_to_a_v25_database(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(
      MIGRATIONS[: APP_SETTINGS_MIGRATION - 1], start=1
    ):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.executescript(
      """
      INSERT INTO debates (id, topic, config, status, created_at)
        VALUES ('d', 'T', '{}', 'stopped', '2026-01-01T00:00:00+00:00');
      """
    )

    await apply_migrations(conn)
    columns = await _columns(conn, 'app_settings')
    async with conn.execute('SELECT COUNT(*) FROM app_settings') as cursor:
      settings_rows = await cursor.fetchone()
    async with conn.execute('SELECT id FROM debates') as cursor:
      debates = await cursor.fetchall()
  finally:
    await conn.close()

  assert columns == {'key': 'TEXT', 'value': 'TEXT', 'updated_at': 'TEXT'}
  assert settings_rows == (0,)
  assert [tuple(r) for r in debates] == [('d',)]


EXTERNAL_EVIDENCE_MIGRATION = 27


async def test_v27_adds_external_evidence_to_a_v26_database(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(
      MIGRATIONS[: EXTERNAL_EVIDENCE_MIGRATION - 1], start=1
    ):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.executescript(
      """
      INSERT INTO debates (id, topic, config, status, created_at)
        VALUES ('d', 'T', '{}', 'stopped', '2026-01-01T00:00:00+00:00');
      INSERT INTO app_settings VALUES ('log_level', '"DEBUG"', 'x');
      """
    )

    await apply_migrations(conn)
    sources = await _columns(conn, 'external_sources')
    searches = await _columns(conn, 'external_searches')
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    async with conn.execute('SELECT key FROM app_settings') as cursor:
      settings_rows = await cursor.fetchall()
    await conn.execute(
      'INSERT INTO external_sources VALUES'
      " ('d', 'ext-1', 'https://www.ine.es/', NULL, 'INE', NULL, NULL,"
      " '2026-01-01T00:00:00+00:00', '', 'official_statistics', 'fake', 'h')"
    )
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute(
        'INSERT INTO external_sources VALUES'
        " ('d', 'ext-2', 'https://x.es/', NULL, 'x', NULL, NULL,"
        " '2026-01-01T00:00:00+00:00', '', 'verdad', 'fake', 'h')"
      )
    await conn.execute("DELETE FROM debates WHERE id = 'd'")
    async with conn.execute('SELECT COUNT(*) FROM external_sources') as cursor:
      left = await cursor.fetchone()
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert set(sources) == {
    'debate_id',
    'source_id',
    'url',
    'title',
    'publisher',
    'published_date',
    'last_updated',
    'retrieved_at',
    'excerpt',
    'source_kind',
    'provider',
    'query_hash',
  }
  assert {'query', 'query_hash', 'status', 'source_ids', 'cost_call_id'} <= (
    set(searches)
  )
  assert [tuple(r) for r in settings_rows] == [('log_level',)]
  assert left == (0,)


DOCUMENT_ORIGIN_MIGRATION = 29


async def test_v29_adds_document_origin_to_a_v28_database(
  tmp_path: Path,
) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    for version, sql in enumerate(
      MIGRATIONS[: DOCUMENT_ORIGIN_MIGRATION - 1], start=1
    ):
      await conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    await conn.execute(
      'INSERT INTO documents (id, filename, party_id, source_type, format,'
      ' content_hash, status, chunk_count, ingested_at, updated_at)'
      " VALUES ('doc-1', 'a.txt', NULL, 'reference', 'txt', ?, 'indexed', 1,"
      " '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')",
      ('a' * 64,),
    )
    await conn.commit()

    await apply_migrations(conn)
    columns = await _columns(conn, 'documents')
    async with conn.execute('PRAGMA user_version') as cursor:
      user_version = await cursor.fetchone()
    old = await SqliteDocumentRepository(conn).get('doc-1')
    with pytest.raises(sqlite3.IntegrityError):
      await conn.execute("UPDATE documents SET origin = 'otro'")
  finally:
    await conn.close()

  assert user_version == (len(MIGRATIONS),)
  assert {'origin', 'origin_url', 'origin_ref'} <= set(columns)
  assert old is not None
  assert old.origin == 'upload'
  assert old.origin_url is None
  assert old.origin_ref is None
