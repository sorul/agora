"""Preset passages and a fake index for the per-party retrieval quota,
shared by the retrieval and grounding tests."""

from collections.abc import Sequence

from agora.knowledge.embeddings import HashingEmbedder
from agora.knowledge.models import Chunk, RetrievalFilters, RetrievedPassage
from agora.knowledge.retrieval import RetrievalService

EMBEDDER = HashingEmbedder(16)


def passage(
  chunk_id: str, party: str | None, score: float, text: str = 'Texto.'
) -> RetrievedPassage:
  return RetrievedPassage(
    chunk=Chunk(
      chunk_id=chunk_id,
      document_id=chunk_id.split(':')[0],
      index=0,
      text=text,
      page=1,
      section=None,
    ),
    score=score,
    filename=f'{chunk_id.split(":")[0]}.pdf',
    party_id=party,
    source_type='party_program',
  )


class FakeIndex:
  """Returns preset passages by score, honouring the party filter."""

  def __init__(self, *passages: RetrievedPassage) -> None:
    self.passages = passages
    self.calls: list[tuple[int, RetrievalFilters | None]] = []

  @property
  def space_id(self) -> str:
    return EMBEDDER.space_id

  def search(
    self,
    vector: Sequence[float],
    *,
    limit: int,
    filters: RetrievalFilters | None = None,
  ) -> list[RetrievedPassage]:
    self.calls.append((limit, filters))
    found = [
      p
      for p in self.passages
      if filters is None
      or filters.party_ids is None
      or p.party_id in filters.party_ids
    ]
    return sorted(found, key=lambda p: p.score, reverse=True)[:limit]


def service(
  index: FakeIndex,
  *,
  share: float = 0.5,
  min_score: float = 0.82,
  max_chars: int = 4000,
  top_k: int = 6,
) -> RetrievalService:
  return RetrievalService(
    EMBEDDER,
    index,  # type: ignore[arg-type]
    top_k=top_k,
    min_score=min_score,
    max_context_chars=max_chars,
    own_party_share=share,
  )


# PSOE dominates the global ranking; PP's best passages rank below it.
PSOE = tuple(passage(f'psoe:{n}', 'psoe', 0.90 - n / 100) for n in range(6))
# Only PP's first two passages pass the 0.82 floor.
PP = tuple(
  passage(f'pp:{n}', 'pp', score)
  for n, score in enumerate((0.85, 0.84, 0.80, 0.79))
)


def ids(passages: Sequence[RetrievedPassage]) -> list[str]:
  return [p.chunk.chunk_id for p in passages]
