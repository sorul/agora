"""Evidence quality of external results: opinion detection by title,
generic official and academic kinds, kind-aware selection and
near-duplicate removal (brief §7). Never by political orientation."""

from datetime import UTC, datetime

import pytest

from agora.search.classify import classify_source
from agora.search.models import ExternalSource, RawSearchResult, SourceKind
from agora.search.normalize import (
  MAX_OPINION_SOURCES,
  normalize_results,
)

NOW = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)


def normalize(
  raw: list[RawSearchResult], max_results: int = 5
) -> list[ExternalSource]:
  sources, _ = normalize_results(
    raw,
    provider='fake',
    query_hash='h',
    retrieved_at=NOW,
    max_results=max_results,
    max_excerpt_chars=400,
  )
  return sources


@pytest.mark.parametrize(
  'title',
  [
    'Opinión: La privatización de la sanidad',
    'La sanidad pública | Opinión | EL PAÍS',
    'Tribuna | El futuro del sistema sanitario',
    'Tribuna abierta: listas de espera',
    'Columna - Médicos y pacientes',
    'Editorial: el sistema que queremos',
    'Cartas al director: sanidad',
  ],
)
def test_opinion_is_detected_from_the_title(title: str) -> None:
  url = 'https://www.medicosypacientes.com/articulo/sanidad'

  assert classify_source(url, title=title) == 'opinion'


@pytest.mark.parametrize(
  'title',
  [
    None,
    'La editorial Anagrama publica un ensayo sobre sanidad',
    'Las columnas del gasto sanitario',
    'Encuesta de opinión del CIS sobre sanidad',
  ],
)
def test_ordinary_titles_keep_the_domain_kind(title: str | None) -> None:
  url = 'https://www.medicosypacientes.com/articulo/sanidad'

  assert classify_source(url, title=title) == 'unknown'
  assert (
    classify_source('https://elpais.com/sociedad/x.html', title=title)
    == 'journalism'
  )


@pytest.mark.parametrize(
  ('url', 'kind'),
  [
    ('https://www.sanidad.gob.es/estadisticas/listas.htm', 'primary_source'),
    ('https://www.juntadeandalucia.es/salud/informe', 'primary_source'),
    ('https://www.cdc.gov/nchs/data', 'primary_source'),
    ('https://www.gov.uk/government/statistics', 'primary_source'),
    ('https://www.salud.gob.mx/informe', 'primary_source'),
    ('https://www.who.int/data', 'primary_source'),
    ('https://doi.org/10.1016/j.healthpol.2020.01.001', 'primary_source'),
    ('https://pubmed.ncbi.nlm.nih.gov/123456/', 'primary_source'),
    ('https://www.scielo.br/j/csp/a/xyz', 'primary_source'),
    ('https://scielo.isciii.es/scielo.php', 'primary_source'),
    ('https://www.stanford.edu/research', 'primary_source'),
    ('https://www.ox.ac.uk/research', 'primary_source'),
    ('https://www.unizar.es/investigacion', 'primary_source'),
    ('https://ec.europa.eu/eurostat/data', 'official_statistics'),
    ('https://www.ine.es/prensa/epa.htm', 'official_statistics'),
    ('https://www.boe.es/buscar/act.php?id=BOE-A-1', 'legislation'),
    ('https://eur-lex.europa.eu/eli/reg/2016/679/oj', 'legislation'),
    ('https://www.government-watch.com/report', 'unknown'),
    ('https://www.example.com/edu', 'unknown'),
  ],
)
def test_official_and_academic_sources_have_generic_kinds(
  url: str, kind: SourceKind
) -> None:
  assert classify_source(url) == kind


def test_party_domains_still_win_over_title_rules() -> None:
  domains = {'partido-ficticio.es': 'pf'}

  assert (
    classify_source(
      'https://partido-ficticio.es/x', domains, title='Opinión: x'
    )
    == 'party_publication'
  )


def test_primary_evidence_is_preferred_and_opinion_is_capped() -> None:
  raw = [
    RawSearchResult(
      url='https://elpais.com/opinion/2023-01-01/a.html',
      title='La privatización encubierta',
      snippet='Una columna crítica sobre la gestión privada de hospitales.',
    ),
    RawSearchResult(
      url='https://www.lavozdelsur.es/opinion/b',
      title='Sanidad en venta',
      snippet='Otra mirada sobre el negocio de la sanidad y sus efectos.',
    ),
    RawSearchResult(
      url='https://www.publico.es/c',
      title='Columna | Hospitales y beneficios',
      snippet='Un texto de opinión sobre conciertos sanitarios privados.',
    ),
    RawSearchResult(
      url='https://elpais.com/sociedad/d.html',
      title='Las listas de espera bajan en 2025',
      snippet='Los datos del ministerio muestran una reducción de demoras.',
    ),
    RawSearchResult(
      url='https://www.sanidad.gob.es/estadisticas/e.htm',
      title='Sistema de información de listas de espera',
      snippet='Indicadores oficiales de demora quirúrgica por comunidad.',
    ),
  ]

  sources = normalize(raw)

  kinds = [s.source_kind for s in sources]
  assert kinds[0] == 'primary_source'
  assert kinds[1] == 'journalism'
  assert kinds.count('opinion') == MAX_OPINION_SOURCES
  assert kinds[-MAX_OPINION_SOURCES:] == ['opinion'] * MAX_OPINION_SOURCES
  # Provider order is kept within one tier.
  assert [s.url for s in sources if s.source_kind == 'opinion'] == [
    'https://elpais.com/opinion/2023-01-01/a.html',
    'https://www.lavozdelsur.es/opinion/b',
  ]


def test_only_opinion_results_still_return_capped_context() -> None:
  raw = [
    RawSearchResult(url=f'https://blog.example{n}.com/x', title=f'Texto {n}')
    for n in range(4)
  ]

  sources = normalize(raw)

  assert len(sources) == MAX_OPINION_SOURCES


def test_results_repeating_the_same_argument_are_dropped() -> None:
  snippet = (
    'La externalización de hospitales públicos aumenta las listas de '
    'espera y deteriora la atención según varios profesionales.'
  )
  raw = [
    RawSearchResult(
      url='https://www.diario-a.es/x',
      title='La externalización aumenta las listas de espera',
      snippet=snippet,
    ),
    RawSearchResult(
      url='https://www.diario-b.es/y',
      title='La externalización aumenta las listas de espera',
      snippet=snippet.replace('varios', 'muchos'),
    ),
    RawSearchResult(
      url='https://www.diario-c.es/z',
      title='Evaluación de la colaboración público-privada',
      snippet='Un informe compara costes y resultados clínicos entre '
      'centros de gestión directa y concertada durante una década.',
    ),
  ]

  sources = normalize(raw)

  assert [s.url for s in sources] == [
    'https://www.diario-a.es/x',
    'https://www.diario-c.es/z',
  ]


def test_selection_never_exceeds_max_results() -> None:
  raw = [
    RawSearchResult(
      url=f'https://www.ine.es/{n}',
      title=f'Indicador {n}',
      snippet=f'Serie estadística número {n} del instituto.',
    )
    for n in range(8)
  ]

  assert len(normalize(raw, max_results=3)) == 3
