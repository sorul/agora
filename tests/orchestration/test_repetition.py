"""Repetition detection (pure, deterministic): signals, kinds and
exemptions, with the hashing backend or a stub embedder and injected
thresholds."""

from collections.abc import Sequence

from agora.debate.challenges import Challenge, ChallengeStatus
from agora.debate.models import Intervention, InterventionKind
from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.models import Citation
from agora.orchestration.repetition import (
  EmbeddingCache,
  RepetitionConfig,
  TurnFacts,
  check_repetition,
  jaccard,
  normalize,
  shingles,
)

LEXICAL = RepetitionConfig()
HOUSING = (
  'Hay que construir más vivienda pública para bajar los alquileres en '
  'las ciudades, con un plan de diez años financiado por el Estado.'
)
PARAPHRASE = (
  'Para que bajen los alquileres urbanos es necesario levantar vivienda '
  'pública, con un plan de diez años que financie el Estado.'
)
OTHER = (
  'Los avales públicos ayudarían a los jóvenes a comprar su primera '
  'vivienda sin depender de la ayuda familiar.'
)


def row(
  sequence: int,
  speaker: str,
  content: str,
  *,
  kind: InterventionKind = InterventionKind.REPLY,
  chunks: Sequence[str] = (),
  addressed_to: tuple[str, ...] = (),
) -> Intervention:
  return Intervention(
    id=f'i{sequence}',
    debate_id='d1',
    round_number=1,
    sequence=sequence,
    speaker_id=speaker,
    kind=kind,
    content=content,
    addressed_to=addressed_to,
    citations=tuple(
      Citation(
        document_id='doc',
        chunk_id=chunk,
        filename='programa.pdf',
        excerpt='extracto',
      )
      for chunk in chunks
    ),
  )


def topic_change(sequence: int) -> Intervention:
  return row(
    sequence,
    'moderator',
    'Hablemos de sanidad.',
    kind=InterventionKind.TOPIC_CHANGE,
  )


async def check(
  turn: Intervention,
  transcript: Sequence[Intervention],
  *,
  config: RepetitionConfig = LEXICAL,
  cache: EmbeddingCache | None = None,
  **facts: object,
) -> list[tuple[str, str | None, bool]]:
  result = await check_repetition(
    TurnFacts(turn, transcript, **facts),  # type: ignore[arg-type]
    config,
    cache or EmbeddingCache(None),
  )
  return [
    (f.kind, f.compared_intervention_id, f.after_topic_change)
    for f in result.flags
  ]


class StubEmbedder:
  """Vectors by text; counts the texts it embeds."""

  def __init__(self, vectors: dict[str, list[float]]) -> None:
    self.vectors = vectors
    self.embedded: list[str] = []

  async def __call__(self, texts: Sequence[str]) -> list[list[float]]:
    self.embedded.extend(texts)
    return [self.vectors.get(t, [0.0, 0.0, 1.0]) for t in texts]


def test_normalization_ignores_case_accents_and_tags() -> None:
  assert normalize('¡Más VIVIENDA pública! [F1] [sin verificar]') == (
    'mas vivienda publica'
  )
  same = shingles(HOUSING)
  assert jaccard(same, shingles(HOUSING.upper())) == 1.0
  assert jaccard(same, shingles(OTHER)) < 0.1


async def test_an_exact_duplicate_is_flagged() -> None:
  earlier = row(1, 'aa', HOUSING)
  turn = row(3, 'aa', HOUSING.upper() + ' [F2]')

  flags = await check(turn, [earlier, row(2, 'bb', OTHER)])

  assert flags == [('exact', 'i1', False)]


async def test_another_party_saying_the_same_is_not_its_repetition() -> None:
  turn = row(2, 'bb', HOUSING)

  assert await check(turn, [row(1, 'aa', HOUSING)]) == []


async def test_a_different_argument_on_the_same_topic_is_not_flagged() -> None:
  turn = row(2, 'aa', OTHER)

  assert await check(turn, [row(1, 'aa', HOUSING)]) == []


async def test_a_near_duplicate_by_shingles_is_flagged() -> None:
  turn = row(2, 'aa', HOUSING.replace('diez', 'doce'))

  flags = await check(turn, [row(1, 'aa', HOUSING)])

  assert flags == [('near_duplicate', 'i1', False)]


async def test_a_semantic_paraphrase_is_flagged_with_an_embedder() -> None:
  turn = row(2, 'aa', PARAPHRASE)
  transcript = [row(1, 'aa', HOUSING)]
  embedder = StubEmbedder(
    {HOUSING: [1.0, 0.0, 0.0], PARAPHRASE: [0.98, 0.199, 0.0]}
  )

  lexical = await check(turn, transcript)
  semantic = await check(turn, transcript, cache=EmbeddingCache(embedder))

  assert lexical == []
  assert semantic == [('near_duplicate', 'i1', False)]


async def test_the_hashing_backend_flags_a_reordered_turn() -> None:
  reordered = (
    'Con un plan de diez años financiado por el Estado hay que construir '
    'más vivienda pública para bajar los alquileres en las ciudades.'
  )
  hashing = HashingEmbedder(256)

  async def embed(texts: Sequence[str]) -> list[list[float]]:
    return hashing.embed_passages(texts)

  config = RepetitionConfig(similarity_threshold=0.9, ngram_threshold=0.95)
  turn = row(2, 'aa', reordered)
  transcript = [row(1, 'aa', HOUSING)]

  assert await check(turn, transcript, config=config) == []
  flags = await check(
    turn, transcript, config=config, cache=EmbeddingCache(embed)
  )
  assert flags == [('near_duplicate', 'i1', False)]


async def test_each_intervention_is_embedded_once() -> None:
  embedder = StubEmbedder({})
  cache = EmbeddingCache(embedder)
  first = row(1, 'aa', HOUSING)
  second = row(2, 'aa', OTHER)

  await check(second, [first], cache=cache)
  await check(row(3, 'aa', PARAPHRASE), [first, second], cache=cache)

  assert sorted(embedder.embedded) == sorted([HOUSING, OTHER, PARAPHRASE])


async def test_a_failing_embedder_falls_back_to_lexical_signals() -> None:
  async def broken(texts: Sequence[str]) -> list[list[float]]:
    raise RuntimeError('model unavailable')

  turn = row(2, 'aa', HOUSING)
  flags = await check(
    turn, [row(1, 'aa', HOUSING)], cache=EmbeddingCache(broken)
  )

  assert flags == [('exact', 'i1', False)]


async def test_a_legitimate_clarification_is_not_flagged() -> None:
  turn = row(3, 'aa', HOUSING)
  transcript = [row(1, 'aa', HOUSING), row(2, 'bb', '@AA ¿puede aclararlo?')]

  for kind in ('clarification', 'question'):
    flags = await check(turn, transcript, answered_kinds=frozenset({kind}))
    assert flags == []
  rebuttal = await check(
    turn, transcript, answered_kinds=frozenset({'challenge'})
  )
  assert rebuttal == [('exact', 'i1', False)]


async def test_new_evidence_on_an_existing_topic_is_not_flagged() -> None:
  earlier = row(1, 'aa', HOUSING, chunks=('c1',))

  new_passage = row(2, 'aa', HOUSING, chunks=('c1', 'c2'))
  same_passage = row(2, 'aa', HOUSING, chunks=('c1',))

  assert await check(new_passage, [earlier]) == []
  assert await check(same_passage, [earlier]) == [('exact', 'i1', False)]


async def test_a_meaningful_change_is_not_flagged() -> None:
  extended = (
    f'{HOUSING} Además, los datos municipales muestran que tres de cada '
    'cuatro solicitudes de vivienda protegida llevan más de dos años sin '
    'respuesta, y proponemos una ventanilla única con plazos legales.'
  )
  # Similar enough to compare (3-gram Jaccard 0.42 >= 0.3), but over half
  # of its words are new: the repeated sentence alone is no repeat.
  config = RepetitionConfig(ngram_threshold=0.3)
  transcript = [row(1, 'aa', HOUSING)]

  extension = await check(row(2, 'aa', extended), transcript, config=config)
  padding = await check(
    row(2, 'aa', f'{HOUSING} Y lo repito.'), transcript, config=config
  )

  assert extension == []
  assert padding == [('near_duplicate', 'i1', False)]


async def test_a_paraphrased_novel_part_is_still_a_repetition() -> None:
  extended = f'{HOUSING} {PARAPHRASE}'
  embedder = StubEmbedder(
    {
      HOUSING: [1.0, 0.0, 0.0],
      extended: [0.99, 0.14, 0.0],
      PARAPHRASE: [0.98, 0.199, 0.0],
    }
  )
  config = RepetitionConfig(ngram_threshold=0.9)

  flags = await check(
    row(2, 'aa', extended),
    [row(1, 'aa', HOUSING)],
    config=config,
    cache=EmbeddingCache(embedder),
  )

  assert flags == [('near_duplicate', 'i1', False)]


async def test_a_repetition_after_a_topic_change_is_marked() -> None:
  transcript = [row(1, 'aa', HOUSING), topic_change(2), row(3, 'bb', OTHER)]

  flags = await check(row(4, 'aa', HOUSING), transcript)

  assert flags == [('exact', 'i1', True)]


async def test_evidence_cited_before_a_topic_change_counts_as_new() -> None:
  transcript = [row(1, 'aa', HOUSING, chunks=('c1',)), topic_change(2)]

  flags = await check(row(3, 'aa', HOUSING, chunks=('c1',)), transcript)

  assert flags == []


async def test_a_circular_exchange_is_detected() -> None:
  question = '@BB su plan de vivienda no explica cómo se financia.'
  answer = '@AA se financia con impuestos a la vivienda vacía.'
  transcript = [
    row(1, 'bb', answer),
    row(2, 'aa', question),
    row(3, 'cc', OTHER),
    row(4, 'bb', answer + ' [F1]'),
  ]
  turn = row(5, 'aa', question, addressed_to=('bb',))
  config = RepetitionConfig()

  result = await check_repetition(
    TurnFacts(turn, transcript, counterparts=('bb',)),
    config,
    EmbeddingCache(None),
  )

  kinds = {f.kind: f for f in result.flags}
  assert set(kinds) == {'exact', 'circular_exchange'}
  circular = kinds['circular_exchange']
  assert circular.counterpart_id == 'bb'
  assert circular.compared_intervention_id == 'i2'


async def test_no_circular_exchange_when_the_other_side_moved_on() -> None:
  question = '@BB su plan de vivienda no explica cómo se financia.'
  transcript = [
    row(1, 'bb', '@AA se financia con impuestos a la vivienda vacía.'),
    row(2, 'aa', question),
    row(3, 'bb', OTHER),
  ]

  result = await check_repetition(
    TurnFacts(row(4, 'aa', question), transcript, counterparts=('bb',)),
    LEXICAL,
    EmbeddingCache(None),
  )

  assert [f.kind for f in result.flags] == ['exact']


def challenge(
  id: int, source_turn: str, *, status: ChallengeStatus
) -> Challenge:
  return Challenge(
    id=id,
    debate_id='d1',
    source_intervention_id=source_turn,
    source_agent_id='aa',
    target_agent_id='bb',
    kind='question',
    status=status,
    round_number=1,
  )


async def test_a_repeated_challenge_already_answered_is_flagged() -> None:
  ask = '@BB ¿cómo financiaría usted la vivienda pública que promete?'
  transcript = [row(1, 'aa', ask), row(2, 'bb', OTHER)]
  answered = challenge(1, 'i1', status=ChallengeStatus.ANSWERED)
  new = challenge(2, 'i3', status=ChallengeStatus.PENDING)

  result = await check_repetition(
    TurnFacts(
      row(3, 'aa', ask),
      transcript,
      created=[new],
      history=[answered, new],
    ),
    LEXICAL,
    EmbeddingCache(None),
  )

  [_, repeated] = result.flags
  assert repeated.kind == 'repeated_challenge'
  assert repeated.challenge_id == 2
  assert repeated.compared_intervention_id == 'i1'


async def test_a_challenge_never_answered_is_not_a_repeated_one() -> None:
  ask = '@BB ¿cómo financiaría usted la vivienda pública que promete?'
  pending = challenge(1, 'i1', status=ChallengeStatus.PENDING)
  new = challenge(2, 'i2', status=ChallengeStatus.PENDING)

  result = await check_repetition(
    TurnFacts(
      row(2, 'aa', ask),
      [row(1, 'aa', ask)],
      created=[new],
      history=[pending, new],
    ),
    LEXICAL,
    EmbeddingCache(None),
  )

  assert [f.kind for f in result.flags] == ['exact']
