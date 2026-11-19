"""Truncated verifier replies are retried once with more room."""

from decimal import Decimal

import pytest
from tests.billing.test_metered import FX, NOW, MemoryCosts, StaticPricing
from tests.verification.conftest import (
  DEBATE,
  PARTICIPANTS,
  Env,
  claim,
  extraction,
  intervention,
  verdict,
  verdicts,
)

from agora.billing.budget import (
  BudgetExceededError,
  BudgetGuard,
  WordTokenCounter,
)
from agora.billing.metered import MeteredLLMClient
from agora.llm.fake import FakeLLM, FakeReply
from agora.llm.ports import LLMClient
from agora.verification.errors import VerificationFailedError
from agora.verification.models import (
  RoundVerificationStatus,
  VerificationStatus,
)
from agora.verification.service import RoundFactCheck

UNEMPLOYMENT = 'El paro bajó un 3 % en 2024.'
PASSAGE = 'Según la estadística oficial, el paro bajó un 3 % en 2024.'
CUT_EXTRACTION = '{"claims": [{"intervention_id": "i1", "quote": "El paro'
CUT_VERDICTS = '{"verdicts": [{"claim_ref": "A1", "status": "supp'


def cut(content: str) -> FakeReply:
  return FakeReply(content, finish_reason='length')


async def run(env: Env, llm: LLMClient, **kw: object) -> RoundFactCheck:
  interventions = await env.store(
    intervention('i1', 'pfn', UNEMPLOYMENT, sequence=1)
  )
  return await env.checker(llm, **kw).verify_round(  # type: ignore[arg-type]
    debate_id=DEBATE,
    round_number=1,
    question='¿Cómo crear empleo?',
    interventions=interventions,
    participants=PARTICIPANTS,
  )


async def stored_error(env: Env) -> str | None:
  stored = await env.repo.get_round(DEBATE, 1)
  assert stored is not None
  assert stored.status is RoundVerificationStatus.FAILED
  return stored.error


async def test_truncated_extraction_is_retried_with_twice_the_room(
  env: Env,
) -> None:
  llm = FakeLLM(
    [cut(CUT_EXTRACTION), extraction(claim('i1', 'Creo', 'opinion'))]
  )

  result = await run(env, llm, extraction_max_tokens=1500)

  assert [r.max_tokens for r in llm.requests] == [1500, 3000]
  assert {r.metadata['purpose'] for r in llm.requests} == {'claim_extraction'}
  assert llm.requests[0].messages == llm.requests[1].messages
  assert result.verification.status is RoundVerificationStatus.COMPLETED
  assert result.llm_calls == 2


async def test_extraction_truncated_twice_fails_as_truncated(
  env: Env,
) -> None:
  llm = FakeLLM([cut(CUT_EXTRACTION), cut(CUT_EXTRACTION)])

  with pytest.raises(
    VerificationFailedError, match=r'^truncated_output: claim_extraction$'
  ):
    await run(env, llm)

  assert len(llm.requests) == 2
  assert await stored_error(env) == 'truncated_output: claim_extraction'


async def test_retry_budget_is_capped(env: Env) -> None:
  llm = FakeLLM([cut(CUT_EXTRACTION), cut(CUT_EXTRACTION)])

  with pytest.raises(VerificationFailedError, match='truncated_output'):
    await run(env, llm, extraction_max_tokens=6000)

  assert [r.max_tokens for r in llm.requests] == [6000, 8192]


async def test_no_retry_when_the_budget_is_already_at_the_cap(
  env: Env,
) -> None:
  llm = FakeLLM([cut(CUT_EXTRACTION)])

  with pytest.raises(VerificationFailedError, match='truncated_output'):
    await run(env, llm, extraction_max_tokens=8192)

  assert len(llm.requests) == 1


async def test_truncated_verification_is_retried_once(env: Env) -> None:
  env.corpus.add('doc-a', PASSAGE, party_id=None)
  llm = FakeLLM(
    [
      extraction(claim('i1', UNEMPLOYMENT)),
      cut(CUT_VERDICTS),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  result = await run(env, llm, verification_max_tokens=2000)

  assert [r.max_tokens for r in llm.requests[1:]] == [2000, 4000]
  [item] = result.claims
  assert item.verdict is not None
  assert item.verdict.status is VerificationStatus.SUPPORTED


async def test_verification_truncated_twice_fails_as_truncated(
  env: Env,
) -> None:
  env.corpus.add('doc-a', PASSAGE, party_id=None)
  llm = FakeLLM(
    [
      extraction(claim('i1', UNEMPLOYMENT)),
      cut(CUT_VERDICTS),
      cut(CUT_VERDICTS),
    ]
  )

  with pytest.raises(
    VerificationFailedError, match=r'^truncated_output: fact_check$'
  ):
    await run(env, llm)

  assert await stored_error(env) == 'truncated_output: fact_check'


async def test_invalid_output_that_was_not_cut_is_not_retried(
  env: Env,
) -> None:
  # The provider said `stop`: unbalanced JSON is a bad reply, not a cut.
  llm = FakeLLM([CUT_EXTRACTION])

  with pytest.raises(
    VerificationFailedError, match=r'^invalid_output: claim_extraction$'
  ):
    await run(env, llm)

  assert len(llm.requests) == 1


async def test_a_retry_that_is_not_cut_but_invalid_is_invalid_output(
  env: Env,
) -> None:
  # The retry finished normally (`stop`) yet is still not valid JSON: a
  # bad reply, not a cut, so no second retry.
  llm = FakeLLM([cut(CUT_EXTRACTION), 'No puedo responder.'])

  with pytest.raises(
    VerificationFailedError, match=r'^invalid_output: claim_extraction$'
  ):
    await run(env, llm)

  assert len(llm.requests) == 2
  assert await stored_error(env) == 'invalid_output: claim_extraction'


async def test_unknown_finish_reason_with_cut_json_counts_as_truncated(
  env: Env,
) -> None:
  llm = FakeLLM(
    [
      FakeReply(CUT_EXTRACTION, finish_reason=None),
      extraction(claim('i1', 'Creo', 'opinion')),
    ]
  )

  result = await run(env, llm)

  assert len(llm.requests) == 2
  assert result.verification.status is RoundVerificationStatus.COMPLETED


async def test_unknown_finish_reason_with_complete_garbage_is_invalid(
  env: Env,
) -> None:
  llm = FakeLLM([FakeReply('No puedo responder.', finish_reason=None)])

  with pytest.raises(VerificationFailedError, match=r'^invalid_output'):
    await run(env, llm)

  assert len(llm.requests) == 1


def metered(
  inner: LLMClient, costs: MemoryCosts, budget: BudgetGuard
) -> MeteredLLMClient:
  return MeteredLLMClient(
    inner,
    pricing=StaticPricing(),
    costs=costs,
    budget=budget,
    default_model='fake/fact-check',
    fx_usd_to_eur=FX,
    token_counter=WordTokenCounter(Decimal('1')),
    clock=lambda: NOW,
  )


async def test_retry_is_metered_as_a_normal_call(env: Env) -> None:
  costs = MemoryCosts()
  inner = FakeLLM(
    [cut(CUT_EXTRACTION), extraction(claim('i1', 'Creo', 'opinion'))]
  )

  await run(env, metered(inner, costs, BudgetGuard(Decimal('10'))))

  assert [r.purpose for r in costs.records] == [
    'claim_extraction',
    'claim_extraction',
  ]
  assert {r.accounting_status for r in costs.records} == {'actual'}


async def test_budget_refusal_of_the_retry_pauses_the_round(
  env: Env,
) -> None:
  # Output costs 0.0001 EUR per token: the first 1000-token reservation
  # fits a 0.2 EUR budget, the 2000-token retry does not.
  costs = MemoryCosts()
  inner = FakeLLM([cut(CUT_EXTRACTION), 'never'])
  client = metered(inner, costs, BudgetGuard(Decimal('0.2')))

  with pytest.raises(BudgetExceededError):
    await run(env, client, extraction_max_tokens=1000)

  assert len(inner.requests) == 1
  assert len(costs.records) == 1
  stored = await env.repo.get_round(DEBATE, 1)
  assert stored is not None
  assert stored.status is RoundVerificationStatus.PAUSED
