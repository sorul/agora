"""The verifier's truncation retry inside the round fact-check stage: it
runs within the attempt's timeout and is cut off by a moderator pause
like any other verifier call (FakeLLM, the hashing embedder, Qdrant
local mode and SQLite under `tmp_path`)."""

import asyncio

from agora.debate.models import DebateStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import RoundVerificationStatus
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import Env
from tests.orchestration.test_runner import run_until

env = documentary.env

PAUSED = RoundVerificationStatus.PAUSED
FAILED = RoundVerificationStatus.FAILED
COMPLETED = RoundVerificationStatus.COMPLETED


class CutThenHangingVerifier(FakeLLM):
  """The first claim extraction comes back cut at `max_tokens`; every
  later fact-check call (the retry first) hangs while `blocking`."""

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())
    self.blocking = True
    self.cut_sent = False
    self.retry_entered = asyncio.Event()
    self.check_tokens: list[int | None] = []

  async def complete(self, request: LLMRequest) -> LLMResponse:
    purpose = request.metadata.get('purpose')
    if purpose not in FACT_CHECK_PURPOSES:
      return await super().complete(request)
    self.check_tokens.append(request.max_tokens)
    if not self.cut_sent:
      self.cut_sent = True
      whole = await super().complete(request)
      return whole.model_copy(
        update={'content': whole.content[:12], 'finish_reason': 'length'}
      )
    if self.blocking:
      self.retry_entered.set()
      await asyncio.Event().wait()
    return await super().complete(request)


async def fact_checker_records(env: Env) -> list[str]:
  records = await SqliteCostRepository(env.conn).list_for_debate('d1')
  return [r.accounting_status for r in records if r.agent_id == 'fact_checker']


async def test_pause_during_the_retry_pauses_the_round(env: Env) -> None:
  await env.create()
  llm = CutThenHangingVerifier()
  runner = env.runner(llm, env.provider)
  await runner.start('d1')
  await asyncio.wait_for(llm.retry_entered.wait(), timeout=30)

  assert await runner.pause('d1') is True

  repo = SqliteVerificationRepository(env.conn)
  [paused] = await repo.list_rounds('d1')
  assert (paused.status, paused.error) == (PAUSED, 'moderator_pause')
  # The retry asked for twice the room of the cut call.
  first, retry = llm.check_tokens
  assert first is not None and retry == first * 2
  # The cut call is settled; the cut-off retry is `incomplete`.
  assert await fact_checker_records(env) == ['actual', 'incomplete']

  llm.blocking = False
  await runner.resume('d1')
  await run_until(env, runner, rounds=1)

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.STOPPED
  [done] = await repo.list_rounds('d1')
  assert (done.status, done.attempt) == (COMPLETED, 2)


async def test_retry_runs_within_the_attempt_timeout(env: Env) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={'fact_check_timeout_seconds': 0.3}
  )
  await env.create()
  llm = CutThenHangingVerifier()
  runner = env.runner(llm, env.provider)

  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.AWAITING_VERIFICATION
  [failed] = await SqliteVerificationRepository(env.conn).list_rounds('d1')
  assert (failed.status, failed.error) == (FAILED, 'timeout')
  assert len(llm.check_tokens) == 2
  assert await fact_checker_records(env) == ['actual', 'incomplete']
