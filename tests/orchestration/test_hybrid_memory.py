"""Hybrid memory on debate runs (FakeLLM, SQLite under `tmp_path`): turns
keep the recent window in full plus an incremental summary of older
turns, metered under `summarizer`, traced, and never used as evidence."""

from typing import Any

from agora.debate.summaries import SummaryStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest
from agora.orchestration.prompts import SUMMARY_HEADER, SUMMARY_TITLE
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.memory_summary_repository import (
  SqliteMemorySummaryRepository,
)
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration import test_runner
from tests.orchestration.test_runner import PARTY_IDS, Env

env = test_runner.env
doc_env = documentary.env

A, B = PARTY_IDS[:2]


def of_purpose(llm: FakeLLM, *purposes: str) -> list[LLMRequest]:
  return [r for r in llm.requests if r.metadata.get('purpose') in purposes]


def batch_ids(request: LLMRequest) -> list[str]:
  return [
    line.split()[1].removeprefix('id=')
    for line in request.messages[-1].content.splitlines()
    if line.startswith('- id=')
  ]


async def run(env: Env, llm: FakeLLM, **config: Any) -> None:
  await env.create(
    party_ids=(A, B),
    rounds=4,
    max_interventions_per_round=4,
    memory_recent_interventions=2,
    **config,
  )
  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')


async def test_older_turns_are_summarized_incrementally(env: Env) -> None:
  llm = test_runner.fake_llm()

  await run(env, llm)

  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  ids = [t.id for t in turns]
  assert len(ids) == 12
  first, second = of_purpose(llm, 'summary')
  assert batch_ids(first) == ids[:4]
  assert batch_ids(second) == ids[4:8]
  stored = await SqliteMemorySummaryRepository(env.conn).list_for_debate('d1')
  assert [(r.version, r.status) for r in stored] == [
    (1, SummaryStatus.VALID),
    (2, SummaryStatus.VALID),
  ]
  assert stored[1].covers_through_intervention_id == ids[7]
  # Cost recorded under the summarizer, linked by the call id.
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  summarizer = [c for c in costs if c.agent_id == 'summarizer']
  assert [c.purpose for c in summarizer] == ['summary', 'summary']
  assert [c.call_id for c in summarizer] == [r.llm_call_id for r in stored]
  traced = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  memory = [e for e in traced if e.kind == 'memory_updated']
  assert [e.payload['version'] for e in memory] == [1, 2]
  assert memory[0].agent_id == 'summarizer'


async def test_turn_prompts_keep_recent_turns_in_full_plus_the_summary(
  env: Env,
) -> None:
  llm = test_runner.fake_llm()

  await run(env, llm)

  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  speakers = of_purpose(llm, 'intervention')
  # Turn 7 (index 6) is the first one after summary v1 (turns 1-4).
  for index, request in enumerate(speakers):
    system, user = (m.content for m in request.messages)
    if index < 6:
      assert SUMMARY_TITLE not in system + user
    else:
      assert user.count(SUMMARY_HEADER) == 1
      assert SUMMARY_TITLE in system
    if index < 2:
      continue
    recent = user.split('Intervenciones recientes:\n', 1)[1]
    for previous in turns[index - 2 : index]:
      assert previous.content in recent


async def test_disabled_summaries_keep_the_recent_window_only(
  env: Env,
) -> None:
  llm = test_runner.fake_llm()

  await run(env, llm, memory_summary_enabled=False)

  assert of_purpose(llm, 'summary') == []
  for request in of_purpose(llm, 'intervention'):
    text = ''.join(m.content for m in request.messages)
    assert SUMMARY_TITLE not in text
    assert 'aún no resumidas' not in text
  stored = await SqliteMemorySummaryRepository(env.conn).list_for_debate('d1')
  assert stored == []


async def test_a_failing_summarizer_never_stops_the_debate(env: Env) -> None:
  responder = SpanishDebateResponder()
  responder.summarizer.mode = 'malformed'
  llm = FakeLLM(responder=responder)

  await run(env, llm)

  debate = await env.debate()
  assert debate.status.value == 'finished'
  stored = await SqliteMemorySummaryRepository(env.conn).list_for_debate('d1')
  assert stored and all(r.status is SummaryStatus.REJECTED for r in stored)
  # Without a valid summary, older turns fall back to excerpts.
  last = of_purpose(llm, 'intervention')[-1].messages[-1].content
  assert 'aún no resumidas' in last and SUMMARY_HEADER not in last


async def test_summaries_never_reach_the_fact_checker_or_the_evidence(
  doc_env: documentary.Env,
) -> None:
  await doc_env.create(
    rounds=3, max_interventions_per_round=4, memory_recent_interventions=2
  )
  llm = documentary.fake_llm()

  await doc_env.run(llm, doc_env.provider)

  summaries = of_purpose(llm, 'summary')
  assert summaries
  summarized = [
    r
    for r in of_purpose(llm, 'intervention')
    if SUMMARY_HEADER in r.messages[-1].content
  ]
  assert summarized
  for request in summarized:
    user = request.messages[-1].content
    evidence = user.split('<documentos>', 1)[1].split('</documentos>', 1)[0]
    assert SUMMARY_TITLE not in evidence
  for request in of_purpose(llm, *FACT_CHECK_PURPOSES):
    text = ''.join(m.content for m in request.messages)
    assert SUMMARY_TITLE not in text
    assert 'Resumen previo' not in text
