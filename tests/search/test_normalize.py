"""Normalization of raw provider results into `ExternalSource`."""

from datetime import UTC, date, datetime

import pytest

from agora.search.classify import classify_source, publisher_for
from agora.search.models import RawSearchResult, SourceKind
from agora.search.normalize import normalize_results

NOW = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
  ('url', 'kind'),
  [
    ('https://www.boe.es/buscar/act.php?id=BOE-A-2023-12203', 'legislation'),
    ('https://eur-lex.europa.eu/eli/reg/2016/679/oj', 'legislation'),
    ('https://www.ine.es/prensa/epa_tabla.htm', 'official_statistics'),
    ('https://ec.europa.eu/eurostat/data', 'official_statistics'),
    ('https://www.lamoncloa.gob.es/consejodeministros', 'primary_source'),
    ('https://www.congreso.es/iniciativas', 'primary_source'),
    ('https://elpais.com/economia/2026-01-01/paro.html', 'journalism'),
    ('https://elpais.com/opinion/2026-01-01/tribuna.html', 'opinion'),
    ('https://www.rtve.es/noticias/', 'journalism'),
    ('https://blog.example.com/entrada', 'opinion'),
    ('https://example.com/', 'unknown'),
    ('https://www.partido-ficticio.es/programa', 'unknown'),
  ],
)
def test_sources_are_classified_by_domain(url: str, kind: SourceKind) -> None:
  assert classify_source(url) == kind


def test_party_publications_come_only_from_known_party_domains() -> None:
  domains = {'partido-ficticio.es': 'pf'}

  assert (
    classify_source('https://www.partido-ficticio.es/programa', domains)
    == 'party_publication'
  )
  assert classify_source('https://www.partido-ficticio.es/programa') == (
    'unknown'
  )


def test_publisher_is_derived_from_the_host_when_missing() -> None:
  assert publisher_for('www.boe.es', None) == 'BOE'
  assert publisher_for('www.ine.es', None) == 'INE'
  assert publisher_for('www.example.com', None) == 'example.com'
  assert publisher_for('www.ine.es', 'Instituto Nacional') == (
    'Instituto Nacional'
  )


def test_results_are_normalized_validated_and_deduplicated() -> None:
  raw = [
    RawSearchResult(
      url='https://www.ine.es/prensa/epa.htm#t',
      title='EPA',
      snippet='<b>El paro</b> bajó.',
      date=date(2026, 10, 24),
      last_updated=date(2026, 10, 25),
    ),
    RawSearchResult(url='https://www.ine.es/prensa/epa.htm', title='Copia'),
    RawSearchResult(url='http://127.0.0.1/admin', title='Interno'),
    RawSearchResult(url='javascript:alert(1)', title='JS'),
    RawSearchResult(url='https://www.boe.es/a', title=None, snippet=None),
  ]

  sources, dropped = normalize_results(
    raw,
    provider='fake',
    query_hash='h',
    retrieved_at=NOW,
    max_results=5,
    max_excerpt_chars=200,
  )

  assert dropped == 2
  assert [s.url for s in sources] == [
    'https://www.ine.es/prensa/epa.htm',
    'https://www.boe.es/a',
  ]
  epa, boe = sources
  assert epa.excerpt == 'El paro bajó.'
  assert epa.published_date == date(2026, 10, 24)
  assert epa.last_updated == date(2026, 10, 25)
  assert epa.publisher == 'INE'
  assert epa.source_kind == 'official_statistics'
  assert epa.retrieved_at == NOW
  assert epa.provider == 'fake'
  # Missing metadata is never invented.
  assert boe.title is None
  assert boe.published_date is None
  assert boe.last_updated is None
  assert boe.excerpt == ''


def test_result_count_and_excerpt_size_are_bounded() -> None:
  raw = [
    RawSearchResult(url=f'https://example.com/{i}', snippet='x' * 5000)
    for i in range(10)
  ]

  sources, dropped = normalize_results(
    raw,
    provider='fake',
    query_hash='h',
    retrieved_at=NOW,
    max_results=3,
    max_excerpt_chars=150,
  )

  assert len(sources) == 3
  assert dropped == 0
  assert all(len(s.excerpt) <= 150 for s in sources)
