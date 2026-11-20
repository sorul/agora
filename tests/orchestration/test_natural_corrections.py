"""Correction metadata never reaches the audience: the speak path
withholds the trailing metadata block and filters legacy inline markers
out of the stream (FakeLLM, SQLite under `tmp_path`)."""

import asyncio
from collections.abc import AsyncIterator

from agora.debate.models import DebateStatus
from agora.llm.fake import FakeLLM
from agora.llm.ports import LLMRequest, StreamEvent, TextDelta
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.orchestration import test_runner
from tests.orchestration.test_runner import Env

env = test_runner.env

TURN = (
  'Empiezo. [RECTIFICO V-abcdef] Rectifico mi afirmación anterior sobre '
  'las viviendas previstas. Según [F1], [sin verificar]. '
  '[RECTIFICO V-ab12] queda tal cual.'
)
VISIBLE = (
  'Empiezo. Rectifico mi afirmación anterior sobre las viviendas '
  'previstas. Según [F1], [sin verificar]. [RECTIFICO V-ab12] queda tal '
  'cual.'
)


def tokens_by_intervention(env: Env) -> dict[str, str]:
  joined: dict[str, str] = {}
  for event in env.bus.of_type('intervention.token'):
    assert event.intervention_id is not None
    joined[event.intervention_id] = (
      joined.get(event.intervention_id, '') + event.payload['text']
    )
  return joined


async def test_streamed_and_persisted_text_match_without_markers(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=2
  )
  # Three-character chunks split every marker across deltas.
  llm = FakeLLM(responder=lambda request: TURN, chunk_chars=3)
  runner = env.runner(llm)

  await runner.start('d1')
  await runner.wait('d1')

  stored = await SqliteDebateRepository(env.conn).list_interventions('d1')
  streamed = tokens_by_intervention(env)
  assert len(stored) == 2
  for intervention in stored:
    assert intervention.content == VISIBLE
    assert streamed[intervention.id] == intervention.content
  completed = env.bus.of_type('intervention.completed')
  assert {e.payload['intervention']['content'] for e in completed} == {VISIBLE}


async def test_the_word_limit_counts_visible_words(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    rounds=1,
    max_interventions_per_round=2,
    max_words_per_intervention=20,
  )
  words = [f'p{n}' for n in range(25)]
  # Two markers among the first 20 words never count as words.
  turn = (
    f'[RECONOZCO V-abcdef] {" ".join(words[:10])} [RECTIFICO V-123456] '
    f'{" ".join(words[10:])}'
  )
  llm = FakeLLM(responder=lambda request: turn, chunk_chars=4)
  runner = env.runner(llm)

  await runner.start('d1')
  await runner.wait('d1')

  stored = await SqliteDebateRepository(env.conn).list_interventions('d1')
  visible = ' '.join(words[:20])
  assert [(i.content, i.truncated) for i in stored] == [
    (visible, True),
    (visible, True),
  ]


class HangingLLM(FakeLLM):
  """Streams a turn up to the middle of a marker, then hangs."""

  def __init__(self) -> None:
    super().__init__(responder=lambda request: '')
    self.holding = asyncio.Event()

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    self.requests.append(request)
    yield TextDelta(text='Uno dos ')
    yield TextDelta(text='[RECTIFICO V-ab')
    self.holding.set()
    await asyncio.Event().wait()
    yield TextDelta(text='cdef] nunca')  # pragma: no cover


async def test_cancelling_mid_marker_discards_the_buffer(env: Env) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=2
  )
  llm = HangingLLM()
  runner = env.runner(llm)

  await runner.start('d1')
  await asyncio.wait_for(llm.holding.wait(), 30)
  assert await runner.pause('d1') is True

  debate = await env.debate()
  assert debate.status is DebateStatus.PAUSED
  [cancelled] = env.bus.of_type('intervention.cancelled')
  assert tokens_by_intervention(env) == {cancelled.intervention_id: 'Uno dos'}
  assert await SqliteDebateRepository(env.conn).list_interventions('d1') == []


SENTINEL = '\u27e6METADATOS\u27e7'
BLOCK = '{"correcciones":[{"ref":"V-abcdef","tipo":"rectifica"}]}'


async def test_the_metadata_block_is_never_streamed_nor_persisted(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=2
  )
  turn = f'Vuelvo sobre aquel dato ⟦raro⟧.\n{SENTINEL}{BLOCK}'
  # Three-character chunks split the sentinel across deltas.
  llm = FakeLLM(responder=lambda request: turn, chunk_chars=3)
  runner = env.runner(llm)

  await runner.start('d1')
  await runner.wait('d1')

  stored = await SqliteDebateRepository(env.conn).list_interventions('d1')
  streamed = tokens_by_intervention(env)
  assert len(stored) == 2
  for intervention in stored:
    assert intervention.content == 'Vuelvo sobre aquel dato ⟦raro⟧.'
    assert streamed[intervention.id] == intervention.content


class HangingBlockLLM(FakeLLM):
  """Streams a turn up to the middle of its metadata block, then hangs."""

  def __init__(self) -> None:
    super().__init__(responder=lambda request: '')
    self.holding = asyncio.Event()

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    self.requests.append(request)
    yield TextDelta(text='Uno dos.\n⟦METADA')
    yield TextDelta(text='TOS⟧{"correcciones":[{"ref":"V-ab')
    self.holding.set()
    await asyncio.Event().wait()
    yield TextDelta(text='cdef","tipo":"rectifica"}]}')  # pragma: no cover


async def test_cancelling_mid_block_creates_nothing(env: Env) -> None:
  await env.create(
    parallel_openings=False, rounds=1, max_interventions_per_round=2
  )
  llm = HangingBlockLLM()
  runner = env.runner(llm)

  await runner.start('d1')
  await asyncio.wait_for(llm.holding.wait(), 30)
  assert await runner.pause('d1') is True

  [cancelled] = env.bus.of_type('intervention.cancelled')
  assert tokens_by_intervention(env) == {cancelled.intervention_id: 'Uno dos.'}
  assert await SqliteDebateRepository(env.conn).list_interventions('d1') == []
  assert env.bus.of_type('claim.resolved') == []
  assert env.bus.of_type('correction.recorded') == []
