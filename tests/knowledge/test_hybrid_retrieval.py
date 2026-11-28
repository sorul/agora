"""Hybrid retrieval (Phase 6.1, S3): tables of contents filtered, dense
candidates reranked with a lexical score, `min_score` and the party
quota unchanged. Synthetic chunks only, no real corpus."""

from pathlib import Path

import pytest

from agora.config import Settings
from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.lexical import bm25_scores, terms
from agora.knowledge.policy import build_retrieval_service
from agora.knowledge.retrieval import EMPTY_BELOW_MIN_SCORE, RetrievalService
from agora.knowledge.toc import is_table_of_contents
from tests.knowledge.quota import EMBEDDER, FakeIndex, ids, passage
from tests.knowledge.stack import Stack

TOC_PAGES = (
  'ÍNDICE\nREPARAR EL ESTADO\n'
  '1.1 LA ADMINISTRACIÓN SERÁ RIGUROSA Y EFICAZ - Pág. 12\n'
  '1.2 EL ESTADO DEJARÁ DE ASFIXIAR AL QUE CUMPLE - Pág. 13\n'
  '1.3 LA SANIDAD PÚBLICA ESTARÁ PRESENTE EN TODA ESPAÑA - Pág. 14\n'
  '1.4 VIVIENDA ASEQUIBLE PARA LOS JÓVENES - Pág. 15'
)
TOC_LEADERS = (
  'Fiscalidad justa ........................................ 49\n'
  'La sanidad pública, la gran prioridad ................... 50\n'
  'La educación pública: motor de progreso ................. 52\n'
  'Vivienda digna .......................................... 54'
)
PROSE = (
  'Reforzaremos la sanidad pública con más personal. Como explicamos en '
  'la pág. 12, reduciremos las listas de espera. Cada centro de salud '
  'tendrá más médicos de familia.'
)
NUMBERED_PROSE = (
  '2.1 Sanidad. Contrataremos diez mil profesionales sanitarios. '
  'Reduciremos las listas de espera a la mitad. Abriremos centros nuevos.'
)


def hybrid(
  index: FakeIndex,
  *,
  share: float = 0.0,
  weight: float = 0.05,
  multiplier: int = 4,
  filter_toc: bool = True,
  top_k: int = 3,
) -> RetrievalService:
  return RetrievalService(
    EMBEDDER,
    index,  # type: ignore[arg-type]
    top_k=top_k,
    min_score=0.82,
    max_context_chars=4000,
    own_party_share=share,
    candidate_multiplier=multiplier,
    lexical_weight=weight,
    filter_toc=filter_toc,
  )


@pytest.mark.parametrize('text', [TOC_PAGES, TOC_LEADERS])
def test_tables_of_contents_are_detected(text: str) -> None:
  assert is_table_of_contents(text)


@pytest.mark.parametrize('text', [PROSE, NUMBERED_PROSE, 'Pág. 1', ''])
def test_prose_is_not_a_table_of_contents(text: str) -> None:
  assert not is_table_of_contents(text)


def test_terms_fold_accents_case_stop_words_and_mojibake() -> None:
  assert terms('¿Qué opináis de la PRIVATIZACIÓN de la Sanidad?') == [
    'privat',
    'sanida',
  ]
  assert terms('gesti\x97n pública') == terms('Gestión publica')


def test_bm25_prefers_the_text_sharing_rare_query_terms() -> None:
  scores = bm25_scores(
    'gestión privada de hospitales',
    [
      'La sanidad pública es una prioridad del programa.',
      'Revertiremos la gestión privada de los hospitales públicos.',
      'Más médicos en atención primaria.',
    ],
  )

  assert scores[1] == max(scores)
  assert scores[0] == 0.0


async def test_table_of_contents_is_filtered_even_when_it_ranks_first() -> None:
  index = FakeIndex(
    passage('pp:7', 'pp', 0.90, TOC_PAGES),
    passage('pp:20', 'pp', 0.86, PROSE),
  )

  filtered = await hybrid(index).search('sanidad pública')
  kept = await hybrid(index, filter_toc=False, weight=0.0).search(
    'sanidad pública'
  )

  assert ids(filtered.result.passages) == ['pp:20']
  assert ids(kept.result.passages) == ['pp:7', 'pp:20']


async def test_lexical_overlap_reorders_passages_above_the_floor() -> None:
  index = FakeIndex(
    passage('a:0', 'a', 0.86, 'Ayudas a la dependencia y a los cuidados.'),
    passage('b:0', 'b', 0.85, 'Gestión privada de hospitales públicos.'),
  )

  dense = await hybrid(index, weight=0.0).search('gestión privada hospitales')
  mixed = await hybrid(index).search('gestión privada hospitales')

  assert ids(dense.result.passages) == ['a:0', 'b:0']
  assert ids(mixed.result.passages) == ['b:0', 'a:0']
  # The returned score stays the dense cosine score.
  assert [p.score for p in mixed.result.passages] == [0.85, 0.86]


async def test_lexical_overlap_never_admits_a_passage_below_min_score() -> None:
  index = FakeIndex(
    passage('a:0', 'a', 0.81, 'Gestión privada de hospitales públicos.'),
    passage('b:0', 'b', 0.70, 'Gestión privada de hospitales.'),
  )

  report = await hybrid(index, weight=1.0).search('gestión privada hospitales')

  assert report.result.empty
  assert report.empty_reason == EMPTY_BELOW_MIN_SCORE


async def test_a_larger_pool_is_fetched_and_capped_at_top_k() -> None:
  index = FakeIndex(
    *(passage(f'a:{n}', 'a', 0.90 - n / 100, f'Texto {n}.') for n in range(8))
  )

  report = await hybrid(index, multiplier=4, top_k=3).search('texto')

  assert index.calls == [(12, None)]
  assert len(report.result.passages) == 3


async def test_party_quota_is_kept_with_hybrid_ranking() -> None:
  psoe = (passage(f'psoe:{n}', 'psoe', 0.90 - n / 100) for n in range(6))
  pp = (passage(f'pp:{n}', 'pp', 0.85 - n / 100) for n in range(3))
  index = FakeIndex(*psoe, *pp)

  report = await hybrid(
    index, share=0.5, top_k=6, multiplier=2
  ).search_for_party('vivienda', 'pp')

  got = ids(report.result.passages)
  # ceil(6 * 0.5) = 3 own slots, filled first, then the global ranking.
  assert got[:3] == ['pp:0', 'pp:1', 'pp:2']
  assert len(got) == 6
  assert {call[0] for call in index.calls} == {6, 12}


def test_settings_enable_the_hybrid_ranking_by_default() -> None:
  settings = Settings(_env_file=None)

  assert settings.retrieval_candidate_multiplier == 4
  assert settings.retrieval_lexical_weight == pytest.approx(0.02)
  assert settings.retrieval_filter_toc is True


async def test_factory_service_filters_tables_of_contents(
  stack: Stack, tmp_path: Path
) -> None:
  for name, text in (('indice.txt', TOC_PAGES), ('sanidad.txt', PROSE)):
    await stack.ingestion.ingest(
      text.encode(), name, party_id='pp', source_type='party_program'
    )
  embedder = HashingEmbedder(stack.embedder.dimension)
  settings = Settings(_env_file=None, data_dir=tmp_path, retrieval_min_score=0)
  plain = Settings(
    _env_file=None,
    data_dir=tmp_path,
    retrieval_min_score=0,
    retrieval_filter_toc=False,
  )

  query = 'sanidad pública vivienda'
  filtered = await build_retrieval_service(
    settings, embedder, stack.index
  ).search(query)
  unfiltered = await build_retrieval_service(
    plain, embedder, stack.index
  ).search(query)

  def texts(report_passages: object) -> list[str]:
    return [p.chunk.text for p in report_passages]  # type: ignore[attr-defined]

  assert TOC_PAGES in texts(unfiltered.result.passages)
  assert TOC_PAGES not in texts(filtered.result.passages)
  assert PROSE in texts(filtered.result.passages)
