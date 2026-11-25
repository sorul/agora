"""Failed round verifications pause the debate until the moderator
retries them or continues without them (FakeLLM, the hashing embedder,
Qdrant local mode and SQLite under `tmp_path`)."""

import asyncio
from decimal import Decimal
from typing import Any

import pytest

from agora.debate.models import DebateStatus, RoundStatus
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse
from agora.orchestration.recovery import reconcile_interrupted_debates
from agora.orchestration.runner import (
  DebateAlreadyRunningError,
  DebateNotAwaitingVerificationError,
  DebateNotStartableError,
  DebateRunner,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import RoundVerificationStatus
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import Env
from tests.orchestration.test_round_fact_check import (
  BlockingVerifier,
  fact_check_requests,
  speaker_requests,
)
from tests.orchestration.test_runner import RecordingBus, run_until

env = documentary.env

FAILED = RoundVerificationStatus.FAILED
COMPLETED = RoundVerificationStatus.COMPLETED
LLM_ERROR = 'llm_error: claim_extraction (LLMProviderError)'


class FlakyVerifier(FakeLLM):
  """Debate turns work; fact-check calls fail while `failing` is set."""

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())
    self.failing = True

  async def complete(self, request: LLMRequest) -> LLMResponse:
    purpose = request.metadata.get('purpose')
    if self.failing and purpose in FACT_CHECK_PURPOSES:
      self.requests.append(request)
      raise LLMProviderError('fallo del proveedor', model='x')
    return await super().complete(request)


def priced(env: Env) -> None:
  """Every call costs something, so attempts have distinct costs."""
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal('0.01')}
  )


async def status_of(env: Env) -> tuple[DebateStatus, str | None]:
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  return debate.status, debate.status_reason


async def act(env: Env, runner: DebateRunner, action: str) -> None:
  await getattr(runner, action)('d1')
  await run_until(env, runner, rounds=ROUNDS['target'])


# The debate never finishes by itself: `act` stops it once the round
# after this one starts (set by `awaiting`, default one round).
ROUNDS = {'target': 1}


async def awaiting(
  env: Env, llm: FakeLLM, rounds: int = 1, **config: Any
) -> DebateRunner:
  """A debate whose round 1 verification failed."""
  ROUNDS['target'] = rounds
  await env.create(**config)
  runner = env.runner(llm, env.provider)
  await act(env, runner, 'start')
  assert await status_of(env) == (
    DebateStatus.AWAITING_VERIFICATION,
    'verification_failed',
  )
  return runner


def repo(env: Env) -> SqliteVerificationRepository:
  return SqliteVerificationRepository(env.conn)


async def count(env: Env, table: str) -> int:
  async with env.conn.execute(
    f'SELECT COUNT(*) FROM {table} WHERE debate_id = ?', ('d1',)
  ) as cursor:
    row = await cursor.fetchone()
  assert row is not None
  return int(row[0])


async def test_retry_after_failure_continues_and_completes(env: Env) -> None:
  llm = FlakyVerifier()
  runner = await awaiting(env, llm, rounds=2)
  before = await SqliteDebateRepository(env.conn).list_interventions('d1')
  round_one_turns = len(speaker_requests(llm, 1))

  llm.failing = False
  await act(env, runner, 'retry_verification')

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  rounds = await repo(env).list_rounds('d1')
  assert [(r.round_number, r.status, r.attempt) for r in rounds] == [
    (1, COMPLETED, 2),
    (2, COMPLETED, 1),
  ]
  attempts = await repo(env).list_attempts('d1', round_number=1)
  assert [(a.attempt, a.status, a.error) for a in attempts] == [
    (1, FAILED, LLM_ERROR),
    (2, COMPLETED, None),
  ]
  # Round 1 was never regenerated; round 2 continues the sequence.
  assert len(speaker_requests(llm, 1)) == round_one_turns
  after = await SqliteDebateRepository(env.conn).list_interventions('d1')
  assert after[: len(before)] == before
  assert [i.sequence for i in after] == list(range(1, len(after) + 1))
  assert {i.round_number for i in after[len(before) :]} == {2}
  played = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [(r.number, r.status) for r in played] == [
    (1, RoundStatus.COMPLETED),
    (2, RoundStatus.COMPLETED),
    (3, RoundStatus.CANCELLED),
  ]
  # The retried round's findings reach round 2 as feedback.
  assert all(
    'Verificación independiente acumulada' in r.messages[-1].content
    for r in speaker_requests(llm, 2)
  )
  retried = [
    e.payload
    for e in env.bus.of_type('round.verified')
    if e.payload['round_number'] == 1
  ]
  assert [(p['status'], p['attempt']) for p in retried] == [
    ('failed', 1),
    ('completed', 2),
  ]
  assert [a['attempt'] for a in retried[-1]['attempts']] == [1, 2]


async def test_repeated_retries_keep_history_without_duplicates(
  env: Env,
) -> None:
  priced(env)
  llm = FlakyVerifier()
  runner = await awaiting(env, llm, max_cost_eur=Decimal('5'))

  await act(env, runner, 'retry_verification')
  assert (await status_of(env))[0] is DebateStatus.AWAITING_VERIFICATION
  llm.failing = False
  await act(env, runner, 'retry_verification')

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  [verification] = await repo(env).list_rounds('d1')
  attempts = await repo(env).list_attempts('d1')
  assert [(a.attempt, a.status) for a in attempts] == [
    (1, FAILED),
    (2, FAILED),
    (3, COMPLETED),
  ]
  assert verification.attempt == 3
  # One ledger row per real call; each attempt holds its own share.
  records = await SqliteCostRepository(env.conn).list_for_debate('d1')
  checks = [r for r in records if r.agent_id == 'fact_checker']
  assert len(checks) == len(fact_check_requests(llm))
  total = sum((r.cost_eur for r in checks), Decimal(0))
  assert all(a.cost_eur is not None and a.cost_eur > 0 for a in attempts)
  assert sum((a.cost_eur or Decimal(0) for a in attempts), Decimal(0)) == (
    total
  )
  assert verification.cost_eur == total
  assert all(r.accounting_status != 'pending' for r in records)
  # Claims and evidence come from the successful attempt only.
  claims = await repo(env).list_claims('d1')
  assert len(claims) == verification.claim_count == await count(env, 'claims')
  assert len({c.claim.id for c in claims}) == len(claims)
  assert await count(env, 'verification_attempts') == 3


async def test_skip_continues_without_verification(env: Env) -> None:
  llm = FlakyVerifier()
  runner = await awaiting(env, llm, rounds=2)
  llm.failing = False

  await act(env, runner, 'skip_verification')

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  rounds = await repo(env).list_rounds('d1')
  assert [(r.status, r.error) for r in rounds] == [
    (RoundVerificationStatus.SKIPPED, LLM_ERROR),
    (COMPLETED, None),
  ]
  assert await repo(env).list_claims('d1', round_number=1) == []
  # A skipped round is never presented as verified nor used as feedback.
  for request in speaker_requests(llm, 2):
    assert 'Verificación independiente' not in request.messages[-1].content
  skipped = env.bus.of_type('round.verified')[1].payload
  assert (skipped['round_number'], skipped['status']) == (1, 'skipped')
  assert skipped['findings'] == []


@pytest.mark.parametrize(
  ('action', 'outcome'),
  [
    ('skip_verification', RoundVerificationStatus.SKIPPED),
    ('retry_verification', COMPLETED),
  ],
)
async def test_a_failed_round_waits_then_the_next_round_starts(
  env: Env, action: str, outcome: RoundVerificationStatus
) -> None:
  llm = FlakyVerifier()
  runner = await awaiting(env, llm, rounds=1)
  turns = len(
    [r for r in llm.requests if r.metadata['purpose'] == 'intervention']
  )
  llm.failing = False

  await act(env, runner, action)

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  [verification] = await repo(env).list_rounds('d1')
  assert verification.status is outcome
  # No round limit: the next round started (the helper stopped the debate
  # as it did, before any turn).
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [
    RoundStatus.COMPLETED,
    RoundStatus.CANCELLED,
  ]
  assert (
    len([r for r in llm.requests if r.metadata['purpose'] == 'intervention'])
    == turns
  )


async def test_verifier_timeout_fails_the_round(env: Env) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={'fact_check_timeout_seconds': 0.2}
  )
  llm = BlockingVerifier()

  await awaiting(env, llm)

  [verification] = await repo(env).list_rounds('d1')
  assert (verification.status, verification.error) == (FAILED, 'timeout')
  [attempt] = await repo(env).list_attempts('d1')
  assert (attempt.status, attempt.error) == (FAILED, 'timeout')
  # The cut-off call is settled in the ledger, never left pending.
  records = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert [
    r.accounting_status for r in records if r.agent_id == 'fact_checker'
  ] == ['incomplete']
  error = env.bus.of_type('error')[-1].payload
  assert error['error'] == 'timeout'
  assert 'tiempo' in error['message']


async def test_decisions_require_an_awaiting_debate(env: Env) -> None:
  await env.create()
  runner = env.runner(documentary.fake_llm(), env.provider)

  for action in ('retry_verification', 'skip_verification'):
    with pytest.raises(DebateNotAwaitingVerificationError) as caught:
      await getattr(runner, action)('d1')
    assert caught.value.status is DebateStatus.CREATED

  await act(env, runner, 'start')
  with pytest.raises(DebateNotAwaitingVerificationError):
    await runner.retry_verification('d1')


async def test_an_awaiting_debate_cannot_be_started_again(env: Env) -> None:
  runner = await awaiting(env, FlakyVerifier())

  with pytest.raises(DebateNotStartableError) as caught:
    await runner.start('d1')

  assert caught.value.status is DebateStatus.AWAITING_VERIFICATION


async def test_a_running_retry_rejects_another_decision(env: Env) -> None:
  await awaiting(env, FlakyVerifier())
  blocking = BlockingVerifier()
  runner = env.runner(blocking, env.provider)
  await runner.retry_verification('d1')
  await asyncio.wait_for(blocking.entered.wait(), timeout=10)

  assert (await status_of(env))[0] is DebateStatus.RUNNING
  with pytest.raises(DebateAlreadyRunningError):
    await runner.skip_verification('d1')
  assert await runner.stop('d1')

  assert await status_of(env) == (DebateStatus.STOPPED, 'moderator_stop')


async def test_an_awaiting_debate_survives_a_restart(env: Env) -> None:
  await awaiting(env, FlakyVerifier())

  recovered = await reconcile(env)
  # A fresh runner (a new process) takes the decision.
  runner = env.runner(documentary.fake_llm(), env.provider)
  await act(env, runner, 'retry_verification')

  assert recovered == []
  assert (await status_of(env))[0] is DebateStatus.STOPPED


async def test_a_crash_during_a_retry_keeps_the_debate_awaiting(
  env: Env,
) -> None:
  await awaiting(env, FlakyVerifier(), rounds=2)
  blocking = BlockingVerifier()
  crashed = env.runner(blocking, env.provider)
  await crashed.retry_verification('d1')
  await asyncio.wait_for(blocking.entered.wait(), timeout=10)

  # A new process starts while the retry is still "running".
  recovered = await reconcile(env)
  status = await status_of(env)
  attempts = await repo(env).list_attempts('d1')
  # Clean up the dead process without letting it record anything.
  crashed._settle = _noop  # type: ignore[method-assign]
  ctx = crashed._runs['d1'].context
  assert ctx is not None and ctx.fact_check is not None
  ctx.fact_check._settle_stored = _noop  # type: ignore[method-assign,assignment]
  ctx.fact_check._publish = _noop  # type: ignore[method-assign,assignment]
  await crashed.stop('d1')

  assert [r.reason for r in recovered] == ['verification_failed']
  assert status == (DebateStatus.AWAITING_VERIFICATION, 'verification_failed')
  assert [(a.attempt, a.status, a.error) for a in attempts] == [
    (1, FAILED, LLM_ERROR),
    (2, FAILED, 'interrupted'),
  ]
  records = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert all(r.accounting_status != 'pending' for r in records)

  runner = env.runner(documentary.fake_llm(), env.provider)
  await act(env, runner, 'retry_verification')

  assert (await status_of(env))[0] is DebateStatus.STOPPED
  rounds = await repo(env).list_rounds('d1')
  assert [(r.round_number, r.status, r.attempt) for r in rounds] == [
    (1, COMPLETED, 3),
    (2, COMPLETED, 1),
  ]


async def reconcile(env: Env) -> list[Any]:
  conn = await open_database(env.runner_args['settings'].database_path)
  try:
    return await reconcile_interrupted_debates(
      SqliteRecoveryRepository(conn),
      env.runner_args['checkpointer'],
      RecordingBus(),
    )
  finally:
    await conn.close()


async def _noop(*args: Any, **kwargs: Any) -> None:
  return None
