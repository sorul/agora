"""Verification diagnostics, the claim-extraction cache on retries and
the per-debate usage statistics, on documentary runs over the real local
stack (FakeLLM, hashing embedder, Qdrant local mode, SQLite)."""

import json
import logging
from typing import Any

import pytest

from agora.api.queries import load_usage_diagnostics
from agora.debate.models import DebateStatus
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.ports import LLMRequest, LLMResponse
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import (
  PROGRAM_A,
  PROGRAM_B,
  Env,
)
from tests.orchestration.test_prompt_sizes import grounded_llm
from tests.orchestration.test_runner import run_until

env = documentary.env


class FailingVerifier(FakeLLM):
  """The grounded fake, but `fact_check` calls fail while `failing`."""

  def __init__(self) -> None:
    base = grounded_llm()
    super().__init__(responder=base._responder)
    self.failing = True

  async def complete(self, request: LLMRequest) -> LLMResponse:
    if self.failing and request.metadata.get('purpose') == 'fact_check':
      self.requests.append(request)
      raise LLMProviderError('fallo del proveedor', model='x')
    return await super().complete(request)


def records(
  caplog: pytest.LogCaptureFixture, event: str
) -> list[dict[str, Any]]:
  return [
    r.__dict__ for r in caplog.records if getattr(r, 'event', '') == event
  ]


def purposes(llm: FakeLLM) -> list[str]:
  return [r.metadata['purpose'] for r in llm.requests]


async def test_a_verified_round_is_logged_traced_and_counted(
  env: Env, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO)
  await env.create()

  await env.run(grounded_llm(), env.provider)

  [logged] = records(caplog, 'verification.round')
  assert logged['status'] == 'completed'
  assert logged['claims_extracted'] > 0
  assert logged['claims_verified'] == logged['claims_extracted']
  assert sum(logged['verdicts'].values()) == logged['claims_verified']
  assert logged['evidence_ids']
  assert logged['extraction_cache_hit'] is False
  assert logged['latency_ms'] >= 0
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  checker_calls = [c.call_id for c in costs if c.agent_id == 'fact_checker']
  assert logged['llm_call_ids'] == checker_calls
  assert logged['cost_eur'] is not None

  traced = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  [verification] = [e for e in traced if e.kind == 'verification']
  assert verification.agent_id == 'fact_checker'
  assert verification.payload['verdicts'] == logged['verdicts']
  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  retrievals = [e for e in traced if e.kind == 'retrieval']
  assert len(retrievals) == len(turns)  # one per turn
  assert len(records(caplog, 'rag.retrieval')) == len(turns)
  # Diagnostics never carry document or intervention text.
  dumped = json.dumps(
    [e.payload for e in traced]
    + records(caplog, 'verification.round')
    + records(caplog, 'rag.retrieval'),
    ensure_ascii=False,
    default=str,
  )
  for text in (PROGRAM_A, PROGRAM_B, *(t.content for t in turns)):
    assert text[:40] not in dumped

  stats = await load_usage_diagnostics(env.conn, 'd1')
  by_purpose = {p.purpose: p for p in stats.by_purpose}
  assert {'intervention', 'claim_extraction', 'fact_check'} <= set(by_purpose)
  assert by_purpose['intervention'].calls == len(turns)
  assert sum(p.cost_eur for p in stats.by_purpose) == sum(
    c.cost_eur for c in costs
  )
  assert stats.caches.retrieval_searches == len(turns)
  assert stats.caches.verification_attempts == 1
  assert stats.caches.extraction_cache_hits == 0
  assert stats.summary.purpose == 'summary'


async def test_a_retry_reuses_the_extraction_and_verifies_again(
  env: Env, caplog: pytest.LogCaptureFixture
) -> None:
  caplog.set_level(logging.INFO)
  await env.create()
  llm = FailingVerifier()
  runner = env.runner(llm, env.provider)
  await runner.start('d1')
  await run_until(env, runner, rounds=2)
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.AWAITING_VERIFICATION
  first = len(llm.requests)

  llm.failing = False
  await runner.retry_verification('d1')
  await run_until(env, runner, rounds=2)

  retried = [
    r.metadata['purpose']
    for r in llm.requests[first:]
    if r.metadata.get('round_number') == '1'
    and r.metadata['agent_id'] == 'fact_checker'
  ]
  assert retried == ['fact_check']
  failed, completed = records(caplog, 'verification.round')[:2]
  assert (failed['status'], failed['attempt']) == ('failed', 1)
  assert failed['error'].startswith('llm_error')
  assert completed['attempt'] == 2
  assert completed['extraction_cache_hit'] is True
  stats = await load_usage_diagnostics(env.conn, 'd1')
  assert stats.caches.extraction_cache_hits == 1
  assert stats.caches.verification_attempts == 3  # round 1 twice, round 2


async def test_unknown_debates_have_empty_statistics(env: Env) -> None:
  stats = await load_usage_diagnostics(env.conn, 'missing')

  assert stats.by_agent == ()
  assert stats.by_purpose == ()
  assert stats.summary.calls == 0
  assert stats.caches.retrieval_searches == 0
