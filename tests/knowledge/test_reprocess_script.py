"""`scripts/reprocess_documents.py`: the dry run writes nothing, apply
reindexes through the runtime, and the stored originals never change."""

import asyncio
import hashlib
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from agora.config import Settings
from agora.knowledge.runtime import KnowledgeRuntime
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from tests.knowledge.fixtures import unmapped_font_pdf_bytes

SCRIPT = Path(__file__).parents[2] / 'scripts' / 'reprocess_documents.py'


def _load_script() -> ModuleType:
  spec = importlib.util.spec_from_file_location('reprocess', SCRIPT)
  assert spec is not None and spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def _digests(root: Path) -> dict[str, str]:
  return {
    str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
    for path in sorted(root.rglob('*'))
    # SQLite may create its empty WAL sidecars even for a read-only open.
    if path.is_file() and not path.name.endswith(('-shm', '-wal'))
  }


@pytest.fixture
async def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
  monkeypatch.setenv('AGORA_DATA_DIR', str(tmp_path))
  monkeypatch.setenv('AGORA_EMBEDDING_BACKEND', 'hashing')
  settings = Settings()
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  runtime = KnowledgeRuntime(
    settings, SqliteDocumentRepository(conn), asyncio.Lock()
  )
  await runtime.ingest(
    unmapped_font_pdf_bytes([('GESTIÓN PÚBLICA', 'Sanidad pública.')]),
    'programa.pdf',
    party_id='d21',
    source_type='party_program',
  )
  await runtime.close()
  await conn.close()
  return tmp_path


async def test_dry_run_reports_and_writes_nothing(
  data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
  before = _digests(data_dir)

  code = await _load_script().main([])

  out = capsys.readouterr().out
  assert code == 0
  assert 'dry run (nothing written)' in out
  assert 'historical citations keep their excerpts' in out
  assert 'programa.pdf' in out
  assert 'repaired fonts 1' in out
  assert _digests(data_dir) == before


async def test_apply_reindexes_and_keeps_the_original(
  data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
  documents = data_dir / 'documents'
  originals = _digests(documents)
  script = _load_script()
  document_id = next(documents.iterdir()).name

  code = await script.main(['--apply', '--document', document_id])

  out = capsys.readouterr().out
  assert code == 0
  assert f'{document_id}: updated, status=indexed' in out
  assert _digests(documents) == originals


async def test_apply_needs_an_explicit_target(data_dir: Path) -> None:
  assert await _load_script().main(['--apply']) == 2
  assert await _load_script().main(['--document', 'doc-missing']) == 2
