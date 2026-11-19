"""Per-party retrieval quota: a share of `top_k` is reserved for the
speaking party's documents, the rest comes from the global search."""

from pathlib import Path

import pytest

from agora.config import Settings
from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.models import RetrievalFilters
from agora.knowledge.retrieval import RetrievalService
from tests.knowledge.quota import (
  EMBEDDER,
  PP,
  PSOE,
  FakeIndex,
  ids,
  passage,
  service,
)
from tests.knowledge.stack import CountingEmbedder, open_stack


async def test_own_party_passages_come_first_even_below_global_top() -> None:
  index = FakeIndex(*PSOE, *PP)

  report = await service(index).search_for_party('vivienda', 'pp')

  # ceil(6 * 0.5) = 3 reserved for PP (2 pass the floor), then PSOE.
  assert ids(report.result.passages) == [
    'pp:0',
    'pp:1',
    'psoe:0',
    'psoe:1',
    'psoe:2',
    'psoe:3',
  ]
  assert (3, RetrievalFilters(party_ids=('pp',))) in index.calls
  assert (6, None) in index.calls
  assert report.top_score == pytest.approx(0.90)
  assert report.candidate_count == 9


async def test_share_rounds_up_and_caps_the_own_part() -> None:
  index = FakeIndex(*PSOE, *(passage(f'pp:{n}', 'pp', 0.85) for n in range(6)))

  report = await service(index, share=0.2).search_for_party('x', 'pp')

  # ceil(6 * 0.2) = 2 own passages, never more.
  got = ids(report.result.passages)
  assert got[:2] == ['pp:0', 'pp:1']
  assert [i for i in got if i.startswith('pp')] == ['pp:0', 'pp:1']
  assert len(got) == 6


async def test_quota_is_not_inflated_by_float_rounding() -> None:
  # 25 * 0.28 is 7.000000000000001 in floating point: still 7 slots.
  psoe = (passage(f'psoe:{n}', 'psoe', 0.99 - n / 200) for n in range(25))
  pp = (passage(f'pp:{n}', 'pp', 0.85) for n in range(10))
  index = FakeIndex(*psoe, *pp)

  report = await service(
    index, share=0.28, top_k=25, max_chars=100_000
  ).search_for_party('x', 'pp')

  got = ids(report.result.passages)
  assert len([i for i in got if i.startswith('pp')]) == 7
  assert (7, RetrievalFilters(party_ids=('pp',))) in index.calls


async def test_own_passages_keep_to_their_share_of_the_char_budget() -> None:
  # Share 0.5 of 400 chars: the own part may use 200 of them.
  index = FakeIndex(
    passage('pp:0', 'pp', 0.86, text='a' * 180),
    passage('pp:1', 'pp', 0.85, text='b' * 150),
    passage('psoe:0', 'psoe', 0.90, text='c' * 150),
    passage('psoe:1', 'psoe', 0.89, text='d' * 150),
  )

  report = await service(index, max_chars=400).search_for_party('x', 'pp')

  # pp:1 would push the own part past 200 chars, so the room it leaves
  # goes to the global ranking instead.
  assert ids(report.result.passages) == ['pp:0', 'psoe:0']


async def test_first_own_passage_is_kept_beyond_its_char_share() -> None:
  # Share 0.1 of 400 chars is 40, less than any passage: the best own
  # passage still gets in, the reserved part is never empty for size.
  index = FakeIndex(
    passage('pp:0', 'pp', 0.86, text='a' * 180),
    passage('psoe:0', 'psoe', 0.90, text='c' * 150),
  )

  report = await service(index, share=0.1, max_chars=400).search_for_party(
    'x', 'pp'
  )

  assert ids(report.result.passages) == ['pp:0', 'psoe:0']


async def test_share_zero_is_the_plain_global_search() -> None:
  index = FakeIndex(*PSOE, *PP)
  quota = service(index, share=0.0)

  report = await quota.search_for_party('vivienda', 'pp')
  plain = await quota.search('vivienda')

  assert ids(report.result.passages) == ids(plain.result.passages)
  assert ids(report.result.passages) == [p.chunk.chunk_id for p in PSOE]
  assert all(filters is None for _, filters in index.calls)


async def test_party_without_documents_gets_the_global_result() -> None:
  index = FakeIndex(*PSOE, *PP)

  report = await service(index).search_for_party('vivienda', 'vox')

  assert ids(report.result.passages) == [p.chunk.chunk_id for p in PSOE]


async def test_chunks_found_by_both_searches_appear_once() -> None:
  index = FakeIndex(*PSOE, *PP)

  report = await service(index).search_for_party('vivienda', 'psoe')

  got = ids(report.result.passages)
  assert got == [p.chunk.chunk_id for p in PSOE]
  assert len(got) == len(set(got)) == 6
  assert report.candidate_count == 6


async def test_char_budget_skips_rather_than_truncates() -> None:
  long_own = passage('pp:0', 'pp', 0.84, text='x' * 300)
  short_own = passage('pp:1', 'pp', 0.83, text='y' * 50)
  index = FakeIndex(
    long_own,
    short_own,
    passage('psoe:0', 'psoe', 0.90, text='z' * 120),
    passage('psoe:1', 'psoe', 0.89, text='w' * 120),
  )

  report = await service(index, max_chars=250).search_for_party('x', 'pp')

  # The long own passage does not fit and is skipped whole; the shorter
  # one keeps the reserved slot, then global passages while they fit.
  assert ids(report.result.passages) == ['pp:1', 'psoe:0']
  assert [len(p.chunk.text) for p in report.result.passages] == [50, 120]


async def test_own_passages_below_min_score_are_not_reserved() -> None:
  index = FakeIndex(*PSOE, passage('pp:0', 'pp', 0.70))

  report = await service(index).search_for_party('vivienda', 'pp')

  assert ids(report.result.passages) == [p.chunk.chunk_id for p in PSOE]
  assert report.top_score == pytest.approx(0.90)


async def test_total_never_exceeds_top_k() -> None:
  index = FakeIndex(*PSOE, *(passage(f'pp:{n}', 'pp', 0.85) for n in range(6)))

  report = await service(index, top_k=4).search_for_party('x', 'pp')

  assert ids(report.result.passages) == ['pp:0', 'pp:1', 'psoe:0', 'psoe:1']


async def test_the_query_is_embedded_once() -> None:
  embedder = CountingEmbedder(EMBEDDER)
  quota = RetrievalService(
    embedder,
    FakeIndex(*PSOE, *PP),  # type: ignore[arg-type]
    top_k=6,
    min_score=0.82,
    max_context_chars=4000,
    own_party_share=0.5,
  )

  await quota.search_for_party('vivienda', 'pp')

  assert embedder.queries == 1


async def test_blank_query_finds_nothing() -> None:
  index = FakeIndex(*PSOE, *PP)

  report = await service(index).search_for_party('  ', 'pp')

  assert report.result.empty
  assert index.calls == []


@pytest.mark.parametrize('share', [-0.1, 1.1])
def test_share_outside_unit_interval_is_rejected(share: float) -> None:
  with pytest.raises(ValueError, match='own_party_share'):
    service(FakeIndex(), share=share)


async def test_real_local_index_reserves_the_speakers_program(
  tmp_path: Path,
) -> None:
  stack = await open_stack(tmp_path)
  try:
    for name, data, party in (
      ('a.txt', 'Tren de cercanías gratuito. ' * 5, 'ufs'),
      ('b.txt', 'Vivienda pública en alquiler. ' * 5, 'pfn'),
    ):
      await stack.ingestion.ingest(
        data.encode(), name, party_id=party, source_type='party_program'
      )
    quota = RetrievalService(
      stack.embedder,
      stack.index,
      top_k=1,
      min_score=-1.0,
      max_context_chars=1200,
      own_party_share=1.0,
    )

    report = await quota.search_for_party('tren de cercanías', 'pfn')

    assert [p.party_id for p in report.result.passages] == ['pfn']
  finally:
    await stack.close()


def test_setting_defaults_to_half_and_reads_its_env_var(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  assert Settings(_env_file=None).retrieval_own_party_share == 0.5
  monkeypatch.setenv('AGORA_RETRIEVAL_OWN_PARTY_SHARE', '0')
  assert Settings(_env_file=None).retrieval_own_party_share == 0.0
  monkeypatch.setenv('AGORA_RETRIEVAL_OWN_PARTY_SHARE', '1.5')
  with pytest.raises(ValueError):
    Settings(_env_file=None)


async def test_built_service_honours_the_own_party_share_setting(
  tmp_path: Path,
) -> None:
  from agora.knowledge.policy import build_retrieval_service

  stack = await open_stack(tmp_path)
  try:
    for name, data, party in (
      ('a.txt', 'Tren de cercanías gratuito. ' * 5, 'ufs'),
      ('b.txt', 'Vivienda pública en alquiler. ' * 5, 'pfn'),
    ):
      await stack.ingestion.ingest(
        data.encode(), name, party_id=party, source_type='party_program'
      )
    settings = Settings(
      _env_file=None,
      retrieval_top_k=1,
      retrieval_min_score=-1.0,
      retrieval_own_party_share=1.0,
    )
    built = build_retrieval_service(settings, HashingEmbedder(256), stack.index)

    report = await built.search_for_party('tren de cercanías', 'pfn')

    assert [p.party_id for p in report.result.passages] == ['pfn']
  finally:
    await stack.close()
