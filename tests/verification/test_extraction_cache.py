"""Claim-extraction cache, extraction model override and round
diagnostics of the fact checker (scripted FakeLLM, SQLite)."""

import pytest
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

from agora.debate.models import Intervention
from agora.llm.fake import FakeLLM
from agora.verification import service as service_module
from agora.verification.errors import VerificationFailedError
from agora.verification.models import VerificationStatus
from agora.verification.service import FactChecker, RoundFactCheck

UNEMPLOYMENT = 'El paro bajó un 3 % en 2024.'
OPINION = 'Creo que vamos bien.'
CONTENT = f'{UNEMPLOYMENT} {OPINION}'
PASSAGE = 'Según la estadística oficial, el paro bajó un 3 % en 2024.'


def purposes(llm: FakeLLM) -> list[str]:
  return [r.metadata['purpose'] for r in llm.requests]


def scripted_extraction() -> str:
  return extraction(
    claim('i1', UNEMPLOYMENT), claim('i1', OPINION.rstrip('.'), 'opinion')
  )


def supported() -> str:
  return verdicts(verdict('A1', 'supported', ('E1', 'supports')))


async def verify(
  checker: FactChecker,
  items: list[Intervention],
  *,
  round_number: int = 1,
  attempt: int = 1,
) -> RoundFactCheck:
  return await checker.verify_round(
    debate_id=DEBATE,
    round_number=round_number,
    question='¿Cómo crear empleo?',
    interventions=items,
    participants=PARTICIPANTS,
    attempt=attempt,
  )


async def failed_first_attempt(env: Env) -> list[Intervention]:
  """Round 1 extracted, then failed at verification (invalid reply)."""
  env.corpus.add('doc-a', PASSAGE, party_id=None, source_type='reference')
  items = await env.store(intervention('i1', 'pfn', CONTENT, sequence=1))
  llm = FakeLLM([scripted_extraction(), 'no es JSON'])
  with pytest.raises(VerificationFailedError):
    await verify(env.checker(llm, extraction_cache=env.repo), items)
  assert purposes(llm) == ['claim_extraction', 'fact_check']
  return items


async def test_a_retry_over_unchanged_interventions_skips_extraction(
  env: Env,
) -> None:
  items = await failed_first_attempt(env)
  llm = FakeLLM([supported()])
  checker = env.checker(llm, extraction_cache=env.repo)

  result = await verify(checker, items, attempt=2)

  # Only the verification runs again; its rules are unchanged.
  assert purposes(llm) == ['fact_check']
  assert [c.verdict.status for c in result.claims if c.verdict] == [
    VerificationStatus.SUPPORTED,
    VerificationStatus.NOT_VERIFIABLE,
  ]
  assert checker.last_diagnostics.extraction_cache_hit


async def test_changed_content_extracts_again(env: Env) -> None:
  items = await failed_first_attempt(env)
  edited = [items[0].model_copy(update={'content': CONTENT + ' Más.'})]
  llm = FakeLLM([scripted_extraction(), supported()])
  checker = env.checker(llm, extraction_cache=env.repo)

  await verify(checker, edited, attempt=2)

  assert purposes(llm) == ['claim_extraction', 'fact_check']
  assert not checker.last_diagnostics.extraction_cache_hit


async def test_a_new_prompt_version_extracts_again(
  env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
  items = await failed_first_attempt(env)
  monkeypatch.setattr(service_module, 'PROMPT_VERSION', 'fact-check-next')
  llm = FakeLLM([scripted_extraction(), supported()])

  await verify(env.checker(llm, extraction_cache=env.repo), items, attempt=2)

  assert purposes(llm) == ['claim_extraction', 'fact_check']


async def test_another_extraction_model_extracts_again(env: Env) -> None:
  items = await failed_first_attempt(env)
  llm = FakeLLM([scripted_extraction(), supported()])
  checker = env.checker(
    llm, extraction_cache=env.repo, extraction_model='fake/extractor'
  )

  await verify(checker, items, attempt=2)

  assert [(r.metadata['purpose'], r.model) for r in llm.requests] == [
    ('claim_extraction', 'fake/extractor'),
    ('fact_check', 'fake/fact-check'),
  ]


async def test_without_a_cache_every_attempt_extracts(env: Env) -> None:
  env.corpus.add('doc-a', PASSAGE, party_id=None, source_type='reference')
  items = await env.store(intervention('i1', 'pfn', CONTENT, sequence=1))
  first = FakeLLM([scripted_extraction(), 'no es JSON'])
  with pytest.raises(VerificationFailedError):
    await verify(env.checker(first), items)
  second = FakeLLM([scripted_extraction(), supported()])

  await verify(env.checker(second), items, attempt=2)

  assert purposes(second) == ['claim_extraction', 'fact_check']


async def test_round_diagnostics_count_claims_verdicts_and_calls(
  env: Env,
) -> None:
  env.corpus.add('doc-a', PASSAGE, party_id=None, source_type='reference')
  items = await env.store(intervention('i1', 'pfn', CONTENT, sequence=1))
  llm = FakeLLM([scripted_extraction(), supported()])
  checker = env.checker(llm)

  await verify(checker, items)

  diagnostics = checker.last_diagnostics
  assert diagnostics.claims_extracted == 2
  assert diagnostics.claims_verifiable == 1
  assert diagnostics.claims_verified == 2
  assert diagnostics.verdicts == {'supported': 1, 'not_verifiable': 1}
  assert diagnostics.evidence_chunk_ids == ['doc-a:0000']
  assert diagnostics.llm_call_ids == [
    r.metadata['llm_call_id'] for r in llm.requests
  ]
  assert diagnostics.verification_cache_hits == 0
  assert diagnostics.failure is None

  # The same claim and evidence in a later round: a verification cache
  # hit, no verification call.
  later = await env.store(
    intervention('i2', 'pfn', CONTENT, sequence=2, round_number=2)
  )
  again = FakeLLM(
    [
      extraction(
        claim('i2', UNEMPLOYMENT), claim('i2', OPINION.rstrip('.'), 'opinion')
      )
    ]
  )
  repeat = env.checker(again)
  await verify(repeat, later, round_number=2)
  assert purposes(again) == ['claim_extraction']
  assert repeat.last_diagnostics.verification_cache_hits == 1


async def test_a_failed_round_records_its_failure(env: Env) -> None:
  env.corpus.add('doc-a', PASSAGE, party_id=None, source_type='reference')
  items = await env.store(intervention('i1', 'pfn', CONTENT, sequence=1))
  checker = env.checker(FakeLLM([scripted_extraction(), 'no es JSON']))

  with pytest.raises(VerificationFailedError):
    await verify(checker, items)

  assert checker.last_diagnostics.failure is not None
  assert checker.last_diagnostics.failure.startswith('invalid_output')
  assert checker.last_diagnostics.claims_extracted == 2
