"""Repetition and circularity detection (see `agora.debate.repetition`).

Runs after a party turn was persisted, with no LLM call: deterministic
lexical signals plus the cosine of the debate's *local* embedder (the
knowledge runtime's; without it only the
lexical signals apply). Each intervention is embedded once and cached by
its id for the run. A flag never alters the published text and never
triggers a regeneration; the graph only stores it and lets it shape
later decisions.

Signals between the new turn and an earlier one:

- `exact`: equal normalized text (accents, case, punctuation and
  bracketed tags such as `[F1]` or `[sin verificar]` ignored);
- word 3-gram (shingle) Jaccard >= `ngram_threshold`;
- embedding cosine >= `similarity_threshold` (e5 scores are compressed:
  see `Settings.repetition_similarity_threshold`).

Comparisons:

- the speaker's own earlier turns (the latest `max_compared`): in the
  current topic segment, or before the latest topic change (flag marked
  `after_topic_change`). An exact match wins over a near duplicate; the
  newest match is reported;
- `circular_exchange`: for each party the turn addresses or answers,
  the pair's last turns in the segment alternate `B1, A1, B2, A2` (the
  new turn) with `A2` repeating `A1` and `B2` repeating `B1`: the same
  back-and-forth twice;
- `repeated_challenge`: each challenge the turn created repeats one the
  same target already answered from the same source (the turn repeats
  that challenge's source turn);
- restatement (`RepetitionCheck.restated`, never a stored flag): the
  turn repeats, with the same signals and the meaningful-change
  exemption, another party's turn of the segment (the latest
  `max_compared`) without citing a passage that turn did not cite. It
  is only logged and reminded in the speaker's next prompt; it never
  deprioritizes the speaker nor triggers a regeneration.

Exemptions (a valid argument is never flagged; the same topic alone is
never repetition):

- new evidence: the turn cites a passage (chunk) the speaker had not
  cited in the segment: nothing is flagged;
- legitimate clarification: the turn answers a `clarification` or
  `question` challenge addressed to it: own and circular repetition are
  not flagged (restating to clarify is expected);
- meaningful change: the sentences of the turn not contained in the
  compared one (shingle containment below `ngram_threshold`) hold at
  least `novel_min_share` of its words and, with an embedder, that novel
  part is not itself similar to the compared turn (cosine below
  `similarity_threshold`). A paraphrase is entirely "novel" lexically,
  so its whole-text cosine decides.
"""

import asyncio
import logging
import math
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field

from agora.debate.challenges import Challenge, ChallengeStatus
from agora.debate.models import Intervention, InterventionKind
from agora.debate.ports import RepetitionFlagRepository
from agora.debate.repetition import RepetitionFlag, RepetitionKind
from agora.orchestration.grounding import RetrievalProvider

logger = logging.getLogger(__name__)

Embed = Callable[[Sequence[str]], Awaitable[list[list[float]]]]
"""Embeds passages with the local embedder; may raise."""

# Challenge kinds whose answer may legitimately restate an argument.
CLARIFYING_KINDS = frozenset({'clarification', 'question'})
# Longest text sent to the embedder (a turn is far shorter).
EMBED_MAX_CHARS = 4000

_TAG = re.compile(r'\[[^\]\n]{0,40}\]')
_WORD = re.compile(r'[a-z0-9]+')
_SENTENCE = re.compile(r'(?<=[.!?…])\s+|\n+')


@dataclass(frozen=True)
class RepetitionConfig:
  similarity_threshold: float = 0.94
  ngram_threshold: float = 0.5
  ngram_size: int = 3
  novel_min_share: float = 0.4
  max_compared: int = 8


@dataclass
class RepetitionDetection:
  """A run's repetition detection: where flags are stored, thresholds
  and the run's embedding cache."""

  flags: RepetitionFlagRepository
  config: RepetitionConfig = field(default_factory=RepetitionConfig)
  cache: 'EmbeddingCache' = field(default_factory=lambda: EmbeddingCache(None))
  # Restatements found this run, by the restating intervention's id.
  restated: dict[str, 'Restatement'] = field(default_factory=dict)


def local_embedder(provider: RetrievalProvider) -> Embed:
  """Passages embedded by the knowledge runtime's local embedder (the
  one retrieval uses), off the event loop. Never a remote provider."""

  async def embed(texts: Sequence[str]) -> list[list[float]]:
    service = await provider()
    return await asyncio.to_thread(service.embed_passages, list(texts))

  return embed


def flag_payload(flag: RepetitionFlag) -> dict[str, object]:
  """The `intervention.flagged` event payload."""
  return flag.model_dump(mode='json', exclude={'debate_id', 'intervention_id'})


@dataclass(frozen=True)
class TurnFacts:
  """What the check needs about the persisted turn: the rows before it
  (`transcript`, moderator rows included), the kinds of the challenges
  it answered, the parties it answered or addressed (`counterparts`),
  the challenges it created (stored, with ids) and every challenge of
  the debate (`history`)."""

  intervention: Intervention
  transcript: Sequence[Intervention]
  answered_kinds: frozenset[str] = frozenset()
  counterparts: tuple[str, ...] = ()
  created: Sequence[Challenge] = ()
  history: Sequence[Challenge] = ()


@dataclass(frozen=True)
class Restatement:
  """The turn restates `compared` (another party's earlier turn)."""

  counterpart_id: str
  compared_intervention_id: str
  compared_sequence: int
  ngram_score: float
  embedding_score: float | None = None


@dataclass(frozen=True)
class RepetitionCheck:
  flags: tuple[RepetitionFlag, ...] = ()
  # Why nothing (or only `repeated_challenge`) could be flagged.
  exemption: str | None = None
  restated: tuple[Restatement, ...] = ()


def normalize(text: str) -> str:
  """Casefolded, accent-free words without bracketed tags."""
  folded = unicodedata.normalize('NFKD', _TAG.sub(' ', text).casefold())
  plain = ''.join(c for c in folded if not unicodedata.combining(c))
  return ' '.join(_WORD.findall(plain))


def shingles(text: str, size: int = 3) -> frozenset[tuple[str, ...]]:
  words = normalize(text).split()
  if len(words) < size:
    return frozenset({tuple(words)}) if words else frozenset()
  return frozenset(
    tuple(words[i : i + size]) for i in range(len(words) - size + 1)
  )


def jaccard(
  a: frozenset[tuple[str, ...]], b: frozenset[tuple[str, ...]]
) -> float:
  if not a or not b:
    return 0.0
  return len(a & b) / len(a | b)


def cosine(u: Sequence[float], v: Sequence[float]) -> float:
  dot = sum(x * y for x, y in zip(u, v, strict=True))
  norm = math.sqrt(sum(x * x for x in u)) * math.sqrt(sum(y * y for y in v))
  return 0.0 if norm == 0 else dot / norm


class EmbeddingCache:
  """Vectors of interventions by id, computed once per run. Without an
  embedder, or when it fails, the check uses the lexical signals."""

  def __init__(self, embed: Embed | None) -> None:
    self._embed = embed
    self._vectors: dict[str, list[float]] = {}

  @property
  def available(self) -> bool:
    return self._embed is not None

  async def of(
    self, interventions: Iterable[Intervention]
  ) -> dict[str, list[float]] | None:
    if self._embed is None:
      return None
    rows = {i.id: i for i in interventions}
    missing = [i for i in rows.values() if i.id not in self._vectors]
    if missing:
      vectors = await self._call([i.content for i in missing])
      if vectors is None:
        return None
      for row, vector in zip(missing, vectors, strict=True):
        self._vectors[row.id] = vector
    return {key: self._vectors[key] for key in rows}

  async def text(self, text: str) -> list[float] | None:
    """An uncached vector (the novel part of a turn)."""
    if self._embed is None:
      return None
    vectors = await self._call([text])
    return None if vectors is None else vectors[0]

  async def _call(self, texts: list[str]) -> list[list[float]] | None:
    assert self._embed is not None
    try:
      vectors = await self._embed([t[:EMBED_MAX_CHARS] for t in texts])
    except Exception as error:  # a cancellation is never caught
      logger.warning(
        'Repetition check without embeddings: %s',
        type(error).__name__,
        extra={'event': 'repetition.embedding_unavailable'},
      )
      return None
    if len(vectors) != len(texts):
      return None
    return vectors


@dataclass
class _Scorer:
  config: RepetitionConfig
  cache: EmbeddingCache
  vectors: dict[str, list[float]] | None
  _shingles: dict[str, frozenset[tuple[str, ...]]] = field(default_factory=dict)

  def grams(self, row: Intervention) -> frozenset[tuple[str, ...]]:
    if row.id not in self._shingles:
      self._shingles[row.id] = shingles(row.content, self.config.ngram_size)
    return self._shingles[row.id]

  def scores(
    self, new: Intervention, old: Intervention
  ) -> tuple[float, float | None]:
    gram = jaccard(self.grams(new), self.grams(old))
    if self.vectors is None:
      return gram, None
    return gram, cosine(self.vectors[new.id], self.vectors[old.id])

  def similar(self, gram: float, cos: float | None) -> bool:
    return gram >= self.config.ngram_threshold or (
      cos is not None and cos >= self.config.similarity_threshold
    )

  async def repeats(
    self, new: Intervention, old: Intervention
  ) -> tuple[float, float | None] | None:
    """The scores when `new` repeats `old` (meaningful change exempted),
    else `None`."""
    gram, cos = self.scores(new, old)
    if not self.similar(gram, cos):
      return None
    if await self._meaningful_change(new, old, cos):
      return None
    return gram, cos

  async def _meaningful_change(
    self, new: Intervention, old: Intervention, whole: float | None
  ) -> bool:
    size = self.config.ngram_size
    old_grams = self.grams(old)
    novel: list[str] = []
    total = 0
    for sentence in _SENTENCE.split(new.content):
      words = normalize(sentence).split()
      if not words:
        continue
      total += len(words)
      grams = shingles(sentence, size)
      contained = len(grams & old_grams) / len(grams) if grams else 1.0
      if contained < self.config.ngram_threshold:
        novel.append(sentence)
    novel_words = sum(len(normalize(s).split()) for s in novel)
    if total == 0 or novel_words / total < self.config.novel_min_share:
      return False
    if self.vectors is None:
      return True
    if novel_words == total:
      cos = whole
    else:
      vector = await self.cache.text(' '.join(novel))
      cos = None if vector is None else cosine(vector, self.vectors[old.id])
    return cos is None or cos < self.config.similarity_threshold


async def check_repetition(
  facts: TurnFacts, config: RepetitionConfig, cache: EmbeddingCache
) -> RepetitionCheck:
  """The flags of the persisted turn (see the module doc)."""
  turn = facts.intervention
  if not normalize(turn.content):
    return RepetitionCheck()
  before = [r for r in facts.transcript if r.sequence < turn.sequence]
  changes = [r for r in before if r.kind is InterventionKind.TOPIC_CHANGE]
  floor = changes[-1].sequence if changes else 0
  turns = [r for r in before if r.is_party_turn]
  own = [r for r in turns if r.speaker_id == turn.speaker_id]
  others = [
    r for r in turns if r.sequence > floor and r.speaker_id != turn.speaker_id
  ][-config.max_compared :]
  cited = {c.chunk_id for c in turn.citations}
  earlier = {c.chunk_id for r in own if r.sequence > floor for c in r.citations}
  if cited - earlier:
    return RepetitionCheck(exemption='new_evidence')
  by_id = {r.id: r for r in turns}
  pair_rows = _pair_rows(turn, turns, facts.counterparts, floor)
  compared = [
    *own[-config.max_compared :],
    *(r for rows in pair_rows.values() for r in rows),
    *(by_id[c.source_intervention_id] for c in _answered_like(facts)),
    *others,
  ]
  vectors = await cache.of([turn, *compared]) if compared else None
  scorer = _Scorer(config, cache, vectors)
  flags: list[RepetitionFlag] = []
  clarifying = bool(facts.answered_kinds & CLARIFYING_KINDS)
  if not clarifying:
    own_flag = await _own_repetition(
      scorer, turn, own[-config.max_compared :], floor
    )
    if own_flag is not None:
      flags.append(own_flag)
    for counterpart, rows in pair_rows.items():
      circular = await _circular(scorer, turn, rows, counterpart)
      if circular is not None:
        flags.append(circular)
  for challenge in facts.created:
    repeated = await _repeated_challenge(
      scorer, turn, challenge, facts.history, by_id
    )
    if repeated is not None:
      flags.append(repeated)
  restated: list[Restatement] = []
  if not clarifying and not flags:
    restated = await _restatements(scorer, turn, others)
  exemption = 'clarification' if clarifying else None
  return RepetitionCheck(tuple(flags), exemption, tuple(restated))


async def _restatements(
  scorer: _Scorer, turn: Intervention, others: Sequence[Intervention]
) -> list[Restatement]:
  """At most one restatement: the newest other party's turn the turn
  repeats without citing a passage that turn did not cite."""
  cited = {c.chunk_id for c in turn.citations}
  for row in reversed(others):
    if cited - {c.chunk_id for c in row.citations}:
      continue
    scores = await scorer.repeats(turn, row)
    if scores is not None:
      gram, cos = scores
      return [
        Restatement(
          counterpart_id=row.speaker_id,
          compared_intervention_id=row.id,
          compared_sequence=row.sequence,
          ngram_score=round(gram, 4),
          embedding_score=None if cos is None else round(cos, 4),
        )
      ]
  return []


def _answered_like(facts: TurnFacts) -> list[Challenge]:
  """Answered challenges with the source and target of a created one
  whose source turn is in the transcript."""
  wanted = {
    (c.source_agent_id, c.target_agent_id)
    for c in facts.created
    if not c.is_reply_request
  }
  rows = {r.id for r in facts.transcript if r.is_party_turn}
  return [
    c
    for c in facts.history
    if c.status is ChallengeStatus.ANSWERED
    and not c.is_reply_request
    and (c.source_agent_id, c.target_agent_id) in wanted
    and c.source_intervention_id in rows
    and c.source_intervention_id != facts.intervention.id
  ]


def _flag(
  turn: Intervention,
  kind: RepetitionKind,
  compared: Intervention,
  scores: tuple[float, float | None],
  reason: str,
  **extra: object,
) -> RepetitionFlag:
  gram, cos = scores
  return RepetitionFlag.model_validate(
    {
      'debate_id': turn.debate_id,
      'intervention_id': turn.id,
      'speaker_id': turn.speaker_id,
      'kind': kind,
      'ngram_score': round(gram, 4),
      'embedding_score': None if cos is None else round(cos, 4),
      'compared_intervention_id': compared.id,
      'reason': reason,
      **extra,
    }
  )


def _describe(scores: tuple[float, float | None]) -> str:
  gram, cos = scores
  text = f'3-gram {gram:.2f}'
  return text if cos is None else f'{text}, cosine {cos:.3f}'


async def _own_repetition(
  scorer: _Scorer,
  turn: Intervention,
  own: Sequence[Intervention],
  floor: int,
) -> RepetitionFlag | None:
  text = normalize(turn.content)
  for row in reversed(own):
    if normalize(row.content) == text:
      return _flag(
        turn,
        'exact',
        row,
        (1.0, None),
        f'exact repeat of its intervention #{row.sequence}',
        after_topic_change=row.sequence < floor,
      )
  for row in reversed(own):
    scores = await scorer.repeats(turn, row)
    if scores is not None:
      return _flag(
        turn,
        'near_duplicate',
        row,
        scores,
        f'near duplicate of its intervention #{row.sequence}'
        f' ({_describe(scores)})',
        after_topic_change=row.sequence < floor,
      )
  return None


def _pair_rows(
  turn: Intervention,
  turns: Sequence[Intervention],
  counterparts: Iterable[str],
  floor: int,
) -> dict[str, list[Intervention]]:
  """For each counterpart, the pair's last three turns before this one
  in the segment, when they alternate `B1, A1, B2` (A the speaker)."""
  found: dict[str, list[Intervention]] = {}
  speaker = turn.speaker_id
  for other in dict.fromkeys(counterparts):
    if other == speaker:
      continue
    rows = [
      r
      for r in turns
      if r.sequence > floor and r.speaker_id in (speaker, other)
    ][-3:]
    if [r.speaker_id for r in rows] == [other, speaker, other]:
      found[other] = rows
  return found


async def _circular(
  scorer: _Scorer,
  turn: Intervention,
  rows: Sequence[Intervention],
  counterpart: str,
) -> RepetitionFlag | None:
  first_other, previous, last_other = rows
  own = await scorer.repeats(turn, previous)
  if own is None or await scorer.repeats(last_other, first_other) is None:
    return None
  return _flag(
    turn,
    'circular_exchange',
    previous,
    own,
    f'circular exchange: repeats #{previous.sequence} after #'
    f'{last_other.sequence} repeated #{first_other.sequence}'
    f' ({_describe(own)})',
    counterpart_id=counterpart,
  )


async def _repeated_challenge(
  scorer: _Scorer,
  turn: Intervention,
  challenge: Challenge,
  history: Sequence[Challenge],
  by_id: dict[str, Intervention],
) -> RepetitionFlag | None:
  if challenge.id is None or challenge.is_reply_request:
    return None
  for earlier in history:
    source = by_id.get(earlier.source_intervention_id)
    if (
      source is None
      or source.id == turn.id
      or earlier.status is not ChallengeStatus.ANSWERED
      or earlier.is_reply_request
      or earlier.source_agent_id != challenge.source_agent_id
      or earlier.target_agent_id != challenge.target_agent_id
    ):
      continue
    exact = normalize(source.content) == normalize(turn.content)
    scores = (1.0, None) if exact else await scorer.repeats(turn, source)
    if scores is not None:
      return _flag(
        turn,
        'repeated_challenge',
        source,
        scores,
        f'repeats challenge #{earlier.id} (intervention #{source.sequence})'
        ' already answered',
        counterpart_id=challenge.target_agent_id,
        challenge_id=challenge.id,
      )
  return None
