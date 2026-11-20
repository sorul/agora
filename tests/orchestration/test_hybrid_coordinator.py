"""Hybrid coordinator LLM call: a compact metered request, a validated
JSON answer and a deterministic fallback for every failure."""

import asyncio
import json
from decimal import Decimal
from typing import Any

import pytest

from agora.billing.budget import BudgetExceededError
from agora.debate.models import Intervention, InterventionKind
from agora.llm.errors import LLMError
from agora.llm.fake import FakeLLM
from agora.llm.fake_coordinator import CoordinatorMode, FakeCoordinatorResponder
from agora.llm.ports import LLMRequest, LLMResponse
from agora.orchestration.coordinator import Ambiguity, SpeakerSelected
from agora.orchestration.hybrid_coordinator import (
  COORDINATOR_MAX_TOKENS,
  POSITION_CHARS,
  REASON_MAX_CHARS,
  CoordinationBrief,
  CoordinatorOutcome,
  HybridCoordination,
  build_brief,
  coordinator_messages,
  resolve_ambiguity,
)

PARTICIPANTS = {'aa': 'AA', 'bb': 'BB', 'cc': 'CC'}
FALLBACK = SpeakerSelected(party_id='bb', reason='balance')
AMBIGUITY = Ambiguity(
  candidates=('bb', 'cc'), signals=('answered_challenge',), fallback=FALLBACK
)
CONFIG = HybridCoordination(model='fake/debate', timeout_seconds=1.0)


def turn(sequence: int, speaker: str, content: str) -> Intervention:
  return Intervention(
    id=f'i{sequence}',
    debate_id='d1',
    round_number=2,
    sequence=sequence,
    speaker_id=speaker,
    kind=InterventionKind.REPLY,
    content=content,
  )


def brief() -> CoordinationBrief:
  return build_brief(
    topic='Vivienda',
    transcript=[
      turn(1, 'bb', 'Propongo más vivienda pública. ' * 30),
      turn(2, 'aa', 'Discrepo: el alquiler necesita incentivos fiscales.'),
    ],
    participants=PARTICIPANTS,
    candidates=AMBIGUITY.candidates,
    challenges=[],
  )


async def resolve(
  llm: Any,
  *,
  config: HybridCoordination = CONFIG,
  calls: int = 0,
) -> CoordinatorOutcome:
  return await resolve_ambiguity(
    llm,
    AMBIGUITY,
    brief(),
    config=config,
    debate_id='d1',
    round_number=2,
    calls_this_round=calls,
  )


def fake(mode: CoordinatorMode = 'valid') -> FakeLLM:
  responder = FakeCoordinatorResponder(mode, delay_seconds=5)
  return FakeLLM(responder=responder, delay_for=responder.delay_for)


async def test_a_valid_choice_is_kept_with_its_short_reason() -> None:
  llm = FakeLLM([json.dumps({'speaker': '@cc', 'reason': ' Replica a AA. '})])

  outcome = await resolve(llm)

  assert outcome.decision == SpeakerSelected(
    party_id='cc', reason='balance_llm', note='Replica a AA.'
  )
  [request] = llm.requests
  assert request.metadata == {
    'debate_id': 'd1',
    'agent_id': 'coordinator',
    'purpose': 'coordination',
    'round_number': '2',
    'llm_call_id': outcome.llm_call_id,
  }
  assert request.max_tokens == COORDINATOR_MAX_TOKENS
  assert request.temperature == 0
  assert request.model == 'fake/debate'
  trace = outcome.trace()
  assert trace['llm_called'] and trace['llm_used']
  assert trace['llm_rejected'] is None and trace['fallback_reason'] is None


def test_the_prompt_is_compact_spanish_with_the_criteria() -> None:
  system, user = coordinator_messages(brief())

  assert 'JSON estricto' in system.content
  assert 'no un razonamiento' in system.content
  text = user.content
  assert text.startswith('Tema actual: Vivienda')
  assert '- @AA: «Discrepo: el alquiler necesita incentivos fiscales.»' in text
  assert 'el orden no indica preferencia' in text
  assert '- @CC: aún no ha intervenido' in text
  [bb] = [line for line in text.splitlines() if line.startswith('- @BB: últ')]
  assert len(bb) < POSITION_CHARS + 40 and bb.endswith('…»')
  assert 'interpelaciones sin responder' in text
  assert text.endswith('Elige exactamente uno de: @BB, @CC.')


def test_the_fake_responder_reads_the_real_prompt() -> None:
  system, user = coordinator_messages(brief())
  request = LLMRequest(messages=(system, user))

  answer = json.loads(FakeCoordinatorResponder()(request))

  assert answer['speaker'] == 'BB' and answer['reason']


async def test_a_reply_in_a_code_fence_or_by_party_id_is_accepted() -> None:
  fenced = '```json\n{"speaker": "CC", "reason": "Cambio de tema."}\n```'
  for content in (fenced, '{"speaker": "cc", "reason": "Cambio de tema."}'):
    outcome = await resolve(FakeLLM([content]))
    assert outcome.decision.party_id == 'cc'


@pytest.mark.parametrize(
  ('content', 'cause', 'speaker'),
  [
    ('{"speaker": "ZZ", "reason": "x"}', 'unknown_speaker', 'ZZ'),
    ('{"speaker": "AA", "reason": "x"}', 'ineligible_speaker', 'AA'),
    ('Habla CC.', 'malformed', None),
    ('["CC"]', 'malformed', None),
    ('{"reason": "x"}', 'malformed', None),
    ('{"speaker": "CC"}', 'missing_reason', 'CC'),
    ('{"speaker": "CC", "reason": "  "}', 'missing_reason', 'CC'),
    (
      json.dumps({'speaker': 'CC', 'reason': 'x' * (REASON_MAX_CHARS + 1)}),
      'reason_too_long',
      'CC',
    ),
  ],
)
async def test_an_unusable_reply_falls_back_deterministically(
  content: str, cause: str, speaker: str | None
) -> None:
  outcome = await resolve(FakeLLM([content]))

  assert outcome.decision == FALLBACK
  trace = outcome.trace()
  assert trace['fallback_reason'] == f'llm_rejected:{cause}'
  assert trace['llm_rejected'] == {'speaker': speaker, 'cause': cause}
  assert trace['llm_called'] and not trace['llm_used']


@pytest.mark.parametrize(
  ('mode', 'cause'),
  [
    ('invalid_speaker', 'llm_rejected:unknown_speaker'),
    ('malformed', 'llm_rejected:malformed'),
    ('long_reason', 'llm_rejected:reason_too_long'),
  ],
)
async def test_fake_responder_modes_drive_the_validation(
  mode: CoordinatorMode, cause: str
) -> None:
  outcome = await resolve(fake(mode))

  assert outcome.decision == FALLBACK
  assert outcome.fallback_reason == cause


async def test_a_timeout_falls_back_deterministically() -> None:
  config = HybridCoordination(model='fake/debate', timeout_seconds=0.01)

  outcome = await resolve(fake('timeout'), config=config)

  assert outcome.decision == FALLBACK
  assert outcome.fallback_reason == 'llm_failed:timeout'


class RaisingLLM:
  def __init__(self, error: BaseException) -> None:
    self.error = error
    self.requests: list[LLMRequest] = []

  async def complete(self, request: LLMRequest) -> LLMResponse:
    self.requests.append(request)
    raise self.error


@pytest.mark.parametrize(
  ('error', 'cause'),
  [
    (
      BudgetExceededError(
        'budget_exhausted', estimate_eur=Decimal('1'), remaining_eur=Decimal(0)
      ),
      'llm_failed:budget_exhausted',
    ),
    (LLMError('provider down', model='fake/debate'), 'llm_failed:llm_error'),
    (RuntimeError('boom'), 'llm_failed:error'),
  ],
)
async def test_call_failures_fall_back_deterministically(
  error: Exception, cause: str
) -> None:
  outcome = await resolve(RaisingLLM(error))

  assert outcome.decision == FALLBACK
  assert outcome.fallback_reason == cause
  assert outcome.llm_called


async def test_a_cancellation_propagates() -> None:
  llm = fake('timeout')
  task = asyncio.create_task(resolve(llm))
  while not llm.requests:
    await asyncio.sleep(0)

  task.cancel()

  with pytest.raises(asyncio.CancelledError):
    await task


async def test_disabled_or_capped_coordination_makes_no_call() -> None:
  llm = fake()
  disabled = HybridCoordination(model='fake/debate', enabled=False)

  off = await resolve(llm, config=disabled)
  capped = await resolve(llm, calls=CONFIG.max_calls_per_round)

  assert llm.requests == []
  assert off.decision == capped.decision == FALLBACK
  assert off.fallback_reason == 'llm_skipped:disabled'
  assert capped.fallback_reason == 'llm_skipped:call_cap'
  assert not capped.trace()['llm_called']
