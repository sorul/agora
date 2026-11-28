"""Re-extract stored documents and, on request, rebuild their embeddings.

Dry run (default): reads the managed copies under `documents_dir`
(read-only), extracts them with the current pipeline and prints a
per-document quality report and what a reprocess would change. Nothing
is written: the SQLite database is opened read-only and the vector index
is not opened at all.

    poetry run python scripts/reprocess_documents.py
    poetry run python scripts/reprocess_documents.py --document doc-…

Apply: re-extracts, re-chunks and re-embeds the chosen documents with
`IngestionService.reindex(force=True)` (the same path as
`POST /documents/{id}/reindex?force=true`). Stop the API server first:
Qdrant local mode allows one process at a time.

    poetry run python scripts/reprocess_documents.py --apply --document doc-…
    poetry run python scripts/reprocess_documents.py --apply --all-suspicious

Safety: the uploaded originals are never modified or deleted (reindex
only reads the managed copy), the document rows keep their ids and
metadata, and historical citations keep the excerpt snapshot stored with
each intervention and claim. Chunk ids are positional, so after a
reprocess a chunk id may point at a different passage than the one a
past citation quoted; the stored excerpt remains the reference.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath

import aiosqlite

from agora.config import Settings
from agora.knowledge.chunking import chunk_segments
from agora.knowledge.errors import ExtractionError
from agora.knowledge.extraction import extract_document
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.extraction.pdf import (
  extract_pdf_raw_pages,
  extract_pdf_with_quality,
)
from agora.knowledge.models import (
  Document,
  DocumentFormat,
  ExtractedDocument,
)
from agora.knowledge.quality import ExtractionQuality, count_characters
from agora.knowledge.runtime import KnowledgeRuntime
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)

SAMPLE_CHARS = 90


@dataclass(frozen=True)
class Report:
  document: Document
  quality: ExtractionQuality | None
  new_chunks: int
  sample: tuple[str, str] | None
  error: str | None = None

  @property
  def would_change(self) -> bool:
    if self.quality is None:
      return False
    return (
      self.new_chunks != self.document.chunk_count
      or self.quality.before != self.quality.after
      or self.quality.repaired_fonts > 0
    )


def copy_path(settings: Settings, document: Document) -> Path:
  suffix = PurePath(document.filename).suffix.lower()
  return (
    settings.documents_dir / document.id / f'{document.content_hash}{suffix}'
  )


def _first_change(before: str, after: str) -> tuple[str, str] | None:
  """The first stored line with suspicious characters, and the new line
  that shares most of its words."""
  new_lines = [line for line in after.split('\n') if line]
  for line in before.split('\n'):
    if not count_characters(line).suspicious or not new_lines:
      continue
    words = set(line.split())
    match = max(new_lines, key=lambda new: len(words & set(new.split())))
    return line[:SAMPLE_CHARS], match[:SAMPLE_CHARS]
  return None


def _extract(
  data: bytes, document: Document
) -> tuple[ExtractedDocument, ExtractionQuality, str]:
  if document.format is DocumentFormat.PDF:
    extraction = extract_pdf_with_quality(data)
    old = '\n'.join(
      normalize_text(page) for page in extract_pdf_raw_pages(data)
    )
    return extraction.document, extraction.quality, old
  extracted = extract_document(data, document.filename)
  counts = count_characters(''.join(s.text for s in extracted.segments))
  quality = ExtractionQuality(before=counts, after=counts)
  return extracted, quality, ''


def inspect(settings: Settings, document: Document) -> Report:
  path = copy_path(settings, document)
  try:
    data = path.read_bytes()
  except FileNotFoundError:
    return Report(document, None, 0, None, f'managed copy missing: {path}')
  try:
    extracted, quality, old = _extract(data, document)
  except ExtractionError as error:
    return Report(document, None, 0, None, f'extraction failed: {error}')
  chunks = chunk_segments(
    document.id,
    extracted.segments,
    size=settings.chunk_size,
    overlap=settings.chunk_overlap,
  )
  new_text = '\n'.join(s.text for s in extracted.segments)
  sample = _first_change(old, new_text) if quality.was_suspicious else None
  return Report(document, quality, len(chunks), sample)


def print_report(report: Report) -> None:
  document = report.document
  print(
    f'{document.id}  {document.filename}  party={document.party_id}  '
    f'status={document.status.value}'
  )
  if report.error or report.quality is None:
    print(f'  ERROR: {report.error}')
    return
  quality = report.quality
  print(f'  {quality.summary()}')
  print(
    f'  chunks {document.chunk_count} stored -> {report.new_chunks} '
    f'after reprocess; would change: '
    f'{"yes" if report.would_change else "no"}'
  )
  if quality.was_suspicious:
    print('  the stored text has extraction defects (suspicious before)')
  if report.sample:
    print(f'  e.g. stored : {report.sample[0]!r}')
    print(f'       reproc.: {report.sample[1]!r}')


async def load_documents(settings: Settings) -> list[Document]:
  """Document rows, read through a read-only SQLite connection."""
  uri = f'file:{settings.database_path}?mode=ro'
  async with aiosqlite.connect(uri, uri=True) as conn:
    return await SqliteDocumentRepository(conn).list_documents()


async def apply(settings: Settings, document_ids: Sequence[str]) -> int:
  """Reindex with force through the regular knowledge runtime."""
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  runtime = KnowledgeRuntime(
    settings, SqliteDocumentRepository(conn), asyncio.Lock()
  )
  failures = 0
  try:
    for document_id in document_ids:
      outcome = await runtime.reindex(document_id, force=True)
      document = outcome.document
      print(
        f'{document_id}: {outcome.action}, status={document.status.value}, '
        f'chunks={document.chunk_count}'
      )
      failures += outcome.action == 'failed'
  finally:
    await runtime.close()
    await conn.close()
  return failures


def _parser() -> argparse.ArgumentParser:
  parser = argparse.ArgumentParser(
    description=(
      'Report the extraction quality of stored documents (dry run) or '
      'reindex them. Originals are never modified; historical citations '
      'keep their stored excerpt snapshots.'
    )
  )
  parser.add_argument(
    '--document',
    action='append',
    default=[],
    metavar='ID',
    help='limit to this document id (repeatable)',
  )
  parser.add_argument(
    '--all-suspicious',
    action='store_true',
    help='with --apply: every document whose stored text has defects',
  )
  parser.add_argument(
    '--apply',
    action='store_true',
    help='reindex (re-extract and re-embed); stop the API server first',
  )
  return parser


async def main(argv: Sequence[str] | None = None) -> int:
  args = _parser().parse_args(argv)
  settings = Settings()
  documents = await load_documents(settings)
  if args.document:
    known = {d.id for d in documents}
    missing = [d for d in args.document if d not in known]
    if missing:
      print(f'unknown document ids: {", ".join(missing)}', file=sys.stderr)
      return 2
    documents = [d for d in documents if d.id in args.document]
  reports = [inspect(settings, d) for d in documents]
  print('Mode: ' + ('APPLY' if args.apply else 'dry run (nothing written)'))
  print('Originals are read-only; historical citations keep their excerpts.')
  print()
  for report in reports:
    print_report(report)
  if not args.apply:
    return 0
  if args.all_suspicious:
    targets = [
      r.document.id
      for r in reports
      if r.quality is not None and r.quality.was_suspicious
    ]
  elif args.document:
    targets = [r.document.id for r in reports]
  else:
    print('--apply needs --document ID or --all-suspicious', file=sys.stderr)
    return 2
  if not targets:
    print('\nnothing to reprocess')
    return 0
  print(f'\nreindexing {len(targets)} document(s) with force=True')
  return 1 if await apply(settings, targets) else 0


if __name__ == '__main__':
  sys.exit(asyncio.run(main()))
