"""Every variable prompt section keeps to its budget, however long the
debate, the passages or the findings are."""

from datetime import UTC, datetime

from agora.debate.models import Intervention, InterventionKind
from agora.orchestration.hybrid_coordinator import (
  EXCERPT_CHARS,
  MAX_CHALLENGE_LINES,
  POSITION_CHARS,
  RECENT_TURNS,
  build_brief,
  coordinator_messages,
)
from agora.orchestration.prompts import (
  FEEDBACK_MAX_CHARS,
  SUMMARY_HEADER,
  render_verification_feedback,
)
from agora.orchestration.summary import render_excerpts
from agora.verification.models import VerificationStatus
from tests.knowledge.quota import FakeIndex, passage, service
from tests.orchestration.test_prompts import PERSONAS, _finding

LONG = 'palabra ' * 2000
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def turn(n: int, speaker: str, content: str = LONG) -> Intervention:
  return Intervention(
    id=f'i{n}',
    debate_id='d1',
    round_number=1 + n // 4,
    sequence=n,
    speaker_id=speaker,
    kind=InterventionKind.OPENING,
    content=content,
    created_at=T0,
  )


async def test_retrieved_passages_keep_to_the_char_budget() -> None:
  index = FakeIndex(
    *(
      passage(f'{party}:{n}', party, 0.95 - n / 100, 'x' * (700 + 37 * n))
      for party in ('psoe', 'pp')
      for n in range(8)
    )
  )
  retrieval = service(index, max_chars=2000, top_k=8)

  for report in (
    await retrieval.search('consulta'),
    await retrieval.search_for_party('consulta', 'pp'),
  ):
    passages = report.result.passages
    assert passages
    assert sum(len(p.chunk.text) for p in passages) <= 2000
    assert len({p.chunk.chunk_id for p in passages}) == len(passages)


def test_feedback_keeps_to_its_budget() -> None:
  me, other = PERSONAS[0], PERSONAS[1]
  findings = tuple(
    _finding(
      n,
      me if n % 2 else other,
      VerificationStatus.CONTRADICTED,
      quote='Cita muy larga. ' * 12,
    )
    for n in range(1, 41)
  )

  section = render_verification_feedback(me, PERSONAS, findings)

  assert section is not None
  assert len(section) <= FEEDBACK_MAX_CHARS


def test_the_coordinator_prompt_is_bounded() -> None:
  parties = {p.party.id: p.party.acronym for p in PERSONAS}
  ids = list(parties)
  transcript = [turn(n, ids[n % len(ids)]) for n in range(60)]

  messages = coordinator_messages(
    build_brief(
      topic=LONG,
      transcript=transcript,
      participants=parties,
      candidates=ids,
      challenges=(),
    )
  )

  user = messages[-1].content
  # Topic + recent excerpts + one position per candidate, plus a fixed
  # amount of framing per line.
  bound = (
    EXCERPT_CHARS * (1 + RECENT_TURNS)
    + POSITION_CHARS * len(ids)
    + 120 * (RECENT_TURNS + len(ids) + MAX_CHALLENGE_LINES)
    + 600
  )
  assert len(user) <= bound
  assert LONG not in user


def test_unsummarized_excerpts_keep_to_the_summary_budget() -> None:
  acronyms = {p.party.id: p.party.acronym for p in PERSONAS}
  turns = [turn(n, PERSONAS[n % 2].party.id) for n in range(30)]

  section, shown, truncations = render_excerpts(turns, acronyms, 2000)

  assert section is not None
  assert len(section) <= 2000
  assert 0 < shown < 30
  assert truncations == 30
  assert SUMMARY_HEADER not in section
