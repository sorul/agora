"""Reproducible retrieval benchmark: baseline vs improved (Phase 6.1).

Builds its own temporary indexes from the stored originals and never
touches the application's state: the PDFs under `<data>/documents` are
only read, the embedding model is loaded from `<data>/models` with
`local_files_only`, and every index lives in `--work-dir` (a new temp
directory by default). `data/qdrant` and `data/agora.db` are not opened.

Configurations (same embedder, chunking and quota settings):

* `baseline`: the extraction and dense-only ranking before Phase 6.1.
* `rerank-only`: baseline index (as stored today, no reindex) with the
  hybrid ranking and table-of-contents filter.
* `repair-only`: repaired extraction with the dense-only ranking.
* `improved`: repaired extraction plus the hybrid ranking.
* `--sweep 0.02,0.05`: extra `improved` rows with other lexical weights.

Each query of `benchmarks/retrieval/queries.json` is asked once per
party through `search_for_party`, as a debate turn does. Metrics at K:
P@K (relevant passages / K), R@K (annotated reference passages found /
annotated), coverage (queries with at least one relevant passage),
irrelevant rate (irrelevant / returned) and latency (query embedding
plus search, warm).

    poetry run python scripts/retrieval_benchmark.py [--work-dir DIR]
"""

import argparse
import asyncio
import json
import re
import statistics
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient

from agora.config import Settings
from agora.knowledge.chunking import chunk_segments
from agora.knowledge.embeddings import build_embedder
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.extraction.pdf import (
  extract_pdf,
  extract_pdf_raw_pages,
)
from agora.knowledge.lexical import fold
from agora.knowledge.models import (
  Chunk,
  Document,
  DocumentFormat,
  DocumentStatus,
  ExtractedSegment,
  RetrievedPassage,
)
from agora.knowledge.ports import Embedder
from agora.knowledge.qdrant_index import QdrantVectorIndex
from agora.knowledge.retrieval import RetrievalService
from agora.knowledge.toc import is_table_of_contents
from agora.shared.types import utc_now

ROOT = Path(__file__).resolve().parents[1]
QUERIES = ROOT / 'benchmarks' / 'retrieval' / 'queries.json'


@dataclass(frozen=True)
class Outcome:
  relevant: int
  returned: int
  references_found: int
  references: int
  toc: int
  latency_ms: float


def _segments_baseline(data: bytes) -> list[ExtractedSegment]:
  return [
    ExtractedSegment(text=text, page=number)
    for number, raw in enumerate(extract_pdf_raw_pages(data), start=1)
    if (text := normalize_text(raw))
  ]


def _segments_improved(data: bytes) -> list[ExtractedSegment]:
  return list(extract_pdf(data).segments)


def _document(spec: dict[str, Any], chunk_count: int) -> Document:
  now = utc_now()
  return Document(
    id=spec['document_id'],
    filename=spec['filename'],
    party_id=spec['party_id'],
    source_type=spec['source_type'],
    format=DocumentFormat.PDF,
    content_hash='0' * 64,
    status=DocumentStatus.INDEXED,
    chunk_count=chunk_count,
    ingested_at=now,
    updated_at=now,
  )


def build_index(
  root: Path,
  documents: Sequence[dict[str, Any]],
  data_dir: Path,
  embedder: Embedder,
  settings: Settings,
  *,
  improved: bool,
) -> tuple[QdrantClient, QdrantVectorIndex, int]:
  client = QdrantClient(path=str(root))
  index = QdrantVectorIndex(client, embedder.space_id, embedder.dimension)
  total = 0
  for spec in documents:
    (path,) = (data_dir / 'documents' / spec['document_id']).glob('*.pdf')
    data = path.read_bytes()
    segments = (
      _segments_improved(data) if improved else _segments_baseline(data)
    )
    chunks = chunk_segments(
      spec['document_id'],
      segments,
      size=settings.chunk_size,
      overlap=settings.chunk_overlap,
    )
    vectors = embedder.embed_passages([c.text for c in chunks])
    index.upsert(_document(spec, len(chunks)), chunks, vectors)
    total += len(chunks)
  return client, index, total


def _judge(
  chunk: Chunk, patterns: Sequence[re.Pattern[str]], bad_pages: set[str]
) -> bool:
  if f'{chunk.document_id}:{chunk.page}' in bad_pages:
    return False
  text = ' '.join(fold(chunk.text).split())
  return any(p.search(text) for p in patterns)


async def run_queries(
  service: RetrievalService,
  spec: dict[str, Any],
  bad_pages: set[str],
) -> list[Outcome]:
  outcomes: list[Outcome] = []
  for topic in spec['topics']:
    patterns = [re.compile(p) for p in topic['relevant']]
    references = [
      (r['document_id'], re.compile(r['pattern'])) for r in topic['references']
    ]
    for party in spec['parties']:
      started = time.perf_counter()
      report = await service.search_for_party(topic['query'], party)
      latency = (time.perf_counter() - started) * 1000
      passages: Sequence[RetrievedPassage] = report.result.passages
      texts = [
        (p.chunk.document_id, ' '.join(fold(p.chunk.text).split()))
        for p in passages
      ]
      found = sum(
        1
        for document_id, pattern in references
        if any(d == document_id and pattern.search(t) for d, t in texts)
      )
      outcomes.append(
        Outcome(
          relevant=sum(_judge(p.chunk, patterns, bad_pages) for p in passages),
          returned=len(passages),
          references_found=found,
          references=len(references),
          toc=sum(is_table_of_contents(p.chunk.text) for p in passages),
          latency_ms=latency,
        )
      )
  return outcomes


def summarize(outcomes: Sequence[Outcome], k: int) -> dict[str, float]:
  returned = sum(o.returned for o in outcomes)
  latencies = sorted(o.latency_ms for o in outcomes)
  p95 = latencies[min(len(latencies) - 1, round(0.95 * len(latencies)) - 1)]
  with_refs = [o for o in outcomes if o.references]
  return {
    'P@K': statistics.mean(o.relevant / k for o in outcomes),
    'R@K': statistics.mean(
      o.references_found / o.references for o in with_refs
    ),
    'coverage': statistics.mean(o.relevant > 0 for o in outcomes),
    'irrelevant': (returned - sum(o.relevant for o in outcomes)) / returned
    if returned
    else 0.0,
    'returned': returned / len(outcomes),
    'toc': float(sum(o.toc for o in outcomes)),
    'latency_mean': statistics.mean(latencies),
    'latency_p95': p95,
  }


def service_for(
  embedder: Embedder,
  index: QdrantVectorIndex,
  settings: Settings,
  *,
  hybrid: bool,
) -> RetrievalService:
  return RetrievalService(
    embedder,
    index,
    top_k=settings.retrieval_top_k,
    min_score=settings.retrieval_min_score,
    max_context_chars=settings.retrieval_max_context_chars,
    own_party_share=settings.retrieval_own_party_share,
    candidate_multiplier=(
      settings.retrieval_candidate_multiplier if hybrid else 1
    ),
    lexical_weight=settings.retrieval_lexical_weight if hybrid else 0.0,
    filter_toc=settings.retrieval_filter_toc if hybrid else False,
  )


def print_table(rows: dict[str, dict[str, float]], k: int) -> None:
  header = (
    f'| config | P@{k} | R@{k} | coverage | irrelevant rate | '
    f'passages/query | TOC passages | latency mean ms | latency p95 ms |'
  )
  print(header)
  print('|' + '---|' * 9)
  for name, m in rows.items():
    print(
      f'| {name} | {m["P@K"]:.3f} | {m["R@K"]:.3f} | {m["coverage"]:.3f} '
      f'| {m["irrelevant"]:.3f} | {m["returned"]:.2f} | {m["toc"]:.0f} '
      f'| {m["latency_mean"]:.1f} | {m["latency_p95"]:.1f} |'
    )


async def main(argv: Sequence[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
  parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
  parser.add_argument('--queries', type=Path, default=QUERIES)
  parser.add_argument('--work-dir', type=Path, default=None)
  parser.add_argument(
    '--sweep',
    type=lambda text: [float(v) for v in text.split(',')],
    default=[],
    metavar='W1,W2',
    help='extra improved rows with these lexical weights',
  )
  args = parser.parse_args(argv)
  spec = json.loads(args.queries.read_text(encoding='utf-8'))
  k = int(spec['k'])
  work = Path(tempfile.mkdtemp(prefix='retrieval-bench-', dir=args.work_dir))
  # Only the model directory of `data_dir` is used, read-only.
  model_settings = Settings(
    _env_file=None,
    data_dir=args.data_dir,
    embedding_local_files_only=True,
  )
  settings = Settings(_env_file=None, retrieval_top_k=k)
  embedder = build_embedder(model_settings)
  bad_pages = {
    f'{d["document_id"]}:{page}'
    for d in spec['documents']
    for page in d['irrelevant_pages']
  }
  print(f'work dir: {work}')
  rows: dict[str, dict[str, float]] = {}
  clients: list[QdrantClient] = []
  try:
    indexes: dict[bool, QdrantVectorIndex] = {}
    for improved in (False, True):
      started = time.perf_counter()
      client, index, total = build_index(
        work / ('improved' if improved else 'baseline'),
        spec['documents'],
        args.data_dir,
        embedder,
        settings,
        improved=improved,
      )
      clients.append(client)
      indexes[improved] = index
      label = 'improved' if improved else 'baseline'
      elapsed = time.perf_counter() - started
      print(f'{label} index: {total} chunks in {elapsed:.0f}s')
    embedder.embed_query('calentamiento')  # warm-up
    configs: list[tuple[str, bool, bool, Settings]] = [
      ('baseline', False, False, settings),
      ('repair-only', True, False, settings),
      ('rerank-only', False, True, settings),
      ('improved', True, True, settings),
    ]
    for weight in args.sweep:
      tuned = settings.model_copy(update={'retrieval_lexical_weight': weight})
      configs.append((f'improved w={weight}', True, True, tuned))
    for name, improved, hybrid, chosen in configs:
      service = service_for(embedder, indexes[improved], chosen, hybrid=hybrid)
      outcomes = await run_queries(service, spec, bad_pages)
      rows[name] = summarize(outcomes, k)
  finally:
    for client in clients:
      client.close()
  queries = len(spec['topics']) * len(spec['parties'])
  print(
    f'\n{queries} queries ({len(spec["topics"])} topics x '
    f'{len(spec["parties"])} parties), K={k}, '
    f'min_score={settings.retrieval_min_score}, '
    f'multiplier={settings.retrieval_candidate_multiplier}, '
    f'lexical_weight={settings.retrieval_lexical_weight}\n'
  )
  print_table(rows, k)
  return 0


if __name__ == '__main__':
  raise SystemExit(asyncio.run(main()))
