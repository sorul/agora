"""Migration 28: external citations of interventions and external
evidence of verdicts, kept apart from the local corpus and cascading
from their intervention / claim and from the debate's external sources."""

from datetime import UTC, date, datetime
from pathlib import Path

import aiosqlite
import pytest

from agora.debate.models import Debate, Intervention, InterventionKind
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.external_source_repository import (
  SqliteExternalSourceRepository,
)
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.personas.seed import seed_personas
from agora.search.models import ExternalCitation, ExternalSource
from agora.verification.models import (
  Claim,
  ClaimKind,
  ClaimVerdict,
  EvidenceRelation,
  ExternalEvidenceRef,
  RoundVerification,
  RoundVerificationStatus,
  Uncertainty,
  VerificationStatus,
)
from tests.api.helpers import PARTY_IDS

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
SOURCE = ExternalSource(
  source_id='src-1',
  url='https://www.ine.es/prensa/epa.htm',
  title='Encuesta de Población Activa',
  publisher='www.ine.es',
  published_date=date(2026, 4, 28),
  retrieved_at=T0,
  excerpt='La tasa de paro se situó en el 11 %.',
  source_kind='official_statistics',
  provider='fake',
  query_hash='h',
)


async def _database(path: Path) -> aiosqlite.Connection:
  conn = await open_database(path)
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  await SqliteDebateRepository(conn).add(
    Debate(id='d1', topic='Paro', party_ids=tuple(PARTY_IDS[:2]))
  )
  await SqliteExternalSourceRepository(conn).save_sources(
    [SOURCE], debate_id='d1'
  )
  return conn


def _intervention(**extra: object) -> Intervention:
  return Intervention(
    id='i1',
    debate_id='d1',
    round_number=1,
    sequence=1,
    speaker_id=PARTY_IDS[0],
    kind=InterventionKind.OPENING,
    content='Según la fuente externa [W1], el paro es del 11 %.',
    created_at=T0,
    **extra,  # type: ignore[arg-type]
  )


async def _count(conn: aiosqlite.Connection, table: str) -> int:
  async with conn.execute(f'SELECT COUNT(*) FROM {table}') as cursor:
    row = await cursor.fetchone()
  assert row is not None
  return int(row[0])


async def test_migration_28_upgrades_a_v27_database(tmp_path: Path) -> None:
  conn = await open_database(tmp_path / 'agora.db')
  for version, sql in enumerate(MIGRATIONS[:27], start=1):
    await conn.executescript(
      f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
    )
  try:
    await apply_migrations(conn)
    async with conn.execute('PRAGMA user_version') as cursor:
      row = await cursor.fetchone()
    tables = {}
    for table in (
      'intervention_external_citations',
      'claim_external_evidence',
    ):
      async with conn.execute(f'PRAGMA table_info({table})') as cursor:
        tables[table] = {row[1] for row in await cursor.fetchall()}
  finally:
    await conn.close()

  # Upgraded past 28 to the latest version (later migrations exist).
  assert len(MIGRATIONS) >= 28
  assert row is not None and tuple(row) == (len(MIGRATIONS),)
  assert {'intervention_id', 'debate_id', 'source_id', 'marker'} <= (
    tables['intervention_external_citations']
  )
  assert {'claim_id', 'debate_id', 'source_id', 'marker', 'relation'} <= (
    tables['claim_external_evidence']
  )


async def test_external_citations_round_trip_apart_from_local_ones(
  tmp_path: Path,
) -> None:
  conn = await _database(tmp_path / 'agora.db')
  repo = SqliteDebateRepository(conn)
  try:
    await repo.append_intervention(
      _intervention(external_citations=(ExternalCitation.of('W1', SOURCE),))
    )
    [stored] = await repo.list_interventions('d1')
    local = await _count(conn, 'intervention_citations')
  finally:
    await conn.close()

  [cited] = stored.external_citations
  assert cited.origin == 'external'
  assert cited.marker == 'W1'
  assert cited.url == SOURCE.url
  assert cited.publisher == 'www.ine.es'
  assert cited.published_date == date(2026, 4, 28)
  assert cited.retrieved_at == T0
  assert cited.source_kind == 'official_statistics'
  assert stored.citations == ()
  assert local == 0


async def test_an_unknown_external_source_is_refused(tmp_path: Path) -> None:
  conn = await _database(tmp_path / 'agora.db')
  ghost = SOURCE.model_copy(update={'source_id': 'never-retrieved'})
  try:
    with pytest.raises(Exception):  # noqa: B017 - FK violation
      await SqliteDebateRepository(conn).append_intervention(
        _intervention(external_citations=(ExternalCitation.of('W1', ghost),))
      )
    assert await _count(conn, 'interventions') == 0
  finally:
    await conn.close()


def _claim() -> Claim:
  return Claim(
    id='clm-1',
    debate_id='d1',
    round_number=1,
    intervention_id='i1',
    speaker_id=PARTY_IDS[0],
    party_id=PARTY_IDS[0],
    kind=ClaimKind.FACTUAL,
    quote='el paro es del 11 %',
    text='El paro es del 11 %.',
  )


async def _save_verdict(conn: aiosqlite.Connection) -> None:
  verdict = ClaimVerdict(
    claim_id='clm-1',
    status=VerificationStatus.SUPPORTED,
    explanation='Una fuente externa lo respalda.',
    uncertainty=Uncertainty.MEDIUM,
    external_evidence=(
      ExternalEvidenceRef.of('W1', SOURCE, EvidenceRelation.SUPPORTS),
    ),
  )
  await SqliteVerificationRepository(conn).save_round(
    RoundVerification(
      debate_id='d1',
      round_number=1,
      model='fake',
      status=RoundVerificationStatus.COMPLETED,
    ),
    [_claim()],
    [verdict],
  )


async def test_external_evidence_of_a_verdict_stays_inspectable(
  tmp_path: Path,
) -> None:
  conn = await _database(tmp_path / 'agora.db')
  try:
    await SqliteDebateRepository(conn).append_intervention(_intervention())
    await _save_verdict(conn)
    [item] = await SqliteVerificationRepository(conn).list_claims('d1')
    local = await _count(conn, 'claim_evidence')
  finally:
    await conn.close()

  assert item.verdict is not None
  assert item.verdict.evidence == ()
  [ref] = item.verdict.external_evidence
  assert ref.origin == 'external'
  assert ref.relation is EvidenceRelation.SUPPORTS
  assert (ref.url, ref.retrieved_at) == (SOURCE.url, T0)
  assert ref.published_date == date(2026, 4, 28)
  assert local == 0


async def test_deleting_the_debate_cascades_the_new_tables(
  tmp_path: Path,
) -> None:
  conn = await _database(tmp_path / 'agora.db')
  try:
    await SqliteDebateRepository(conn).append_intervention(
      _intervention(external_citations=(ExternalCitation.of('W1', SOURCE),))
    )
    await _save_verdict(conn)
    before = [
      await _count(conn, t)
      for t in ('intervention_external_citations', 'claim_external_evidence')
    ]
    await conn.execute("DELETE FROM debates WHERE id = 'd1'")
    await conn.commit()
    after = [
      await _count(conn, t)
      for t in (
        'intervention_external_citations',
        'claim_external_evidence',
        'external_sources',
      )
    ]
  finally:
    await conn.close()

  assert before == [1, 1]
  assert after == [0, 0, 0]
