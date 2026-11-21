"""A moderator pause that lands during a round verification (FakeLLM,
the hashing embedder, Qdrant local mode and SQLite under `tmp_path`)."""

import asyncio

from agora.debate.models import DebateStatus, RoundStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import RoundVerificationStatus
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import Env
from tests.orchestration.test_round_fact_check import speaker_requests
from tests.orchestration.test_runner import run_until

env = documentary.env

PAUSED = RoundVerificationStatus.PAUSED
COMPLETED = RoundVerificationStatus.COMPLETED


class GatedVerifier(FakeLLM):
  """Debate turns work; fact-check calls hang while `blocking` is set."""

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())
    self.blocking = True
    self.entered = asyncio.Event()

  async def complete(self, request: LLMRequest) -> LLMResponse:
    if self.blocking and request.metadata.get('purpose') in (
      FACT_CHECK_PURPOSES
    ):
      self.entered.set()
      await asyncio.Event().wait()
    return await super().complete(request)


async def test_pause_during_verification_resumes_only_the_verification(
  env: Env,
) -> None:
  await env.create()
  llm = GatedVerifier()
  runner = env.runner(llm, env.provider)
  await runner.start('d1')
  await asyncio.wait_for(llm.entered.wait(), timeout=30)
  before = await SqliteDebateRepository(env.conn).list_interventions('d1')
  turns = len(speaker_requests(llm, 1))

  assert await runner.pause('d1') is True

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert (debate.status, debate.status_reason) == (
    DebateStatus.PAUSED,
    'moderator_pause',
  )
  repo = SqliteVerificationRepository(env.conn)
  [paused] = await repo.list_rounds('d1')
  assert (paused.status, paused.error) == (PAUSED, 'moderator_pause')
  attempts = await repo.list_attempts('d1', round_number=1)
  assert [(a.attempt, a.status) for a in attempts] == [(1, PAUSED)]
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert all(c.accounting_status != 'pending' for c in costs)
  assert any(c.accounting_status == 'incomplete' for c in costs)
  assert all(
    e.payload['code'] != 'moderator_pause' for e in env.bus.of_type('error')
  )

  llm.blocking = False
  await runner.resume('d1')
  await run_until(env, runner, rounds=2)

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.STOPPED
  # Round 1 was never regenerated: only its verification ran again.
  assert len(speaker_requests(llm, 1)) == turns
  after = await SqliteDebateRepository(env.conn).list_interventions('d1')
  assert after[: len(before)] == before
  assert {i.round_number for i in after[len(before) :]} == {2}
  rounds = await repo.list_rounds('d1')
  assert [(r.round_number, r.status, r.attempt) for r in rounds] == [
    (1, COMPLETED, 2),
    (2, COMPLETED, 1),
  ]
  attempts = await repo.list_attempts('d1', round_number=1)
  assert [(a.attempt, a.status) for a in attempts] == [
    (1, PAUSED),
    (2, COMPLETED),
  ]
  claims = await repo.list_claims('d1', round_number=1)
  assert len(claims) == rounds[0].claim_count
  assert len({c.claim.id for c in claims}) == len(claims)
  played = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in played] == [
    *[RoundStatus.COMPLETED] * 2,
    RoundStatus.CANCELLED,
  ]
