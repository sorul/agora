"""The `fact_check` graph stage over the real local stack (FakeLLM, the
hashing embedder, Qdrant local mode and SQLite under `tmp_path`)."""

import asyncio
import json
import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  RoundStatus,
)
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import (
  RECTIFICATION_SENTENCE,
  SpanishDebateResponder,
)
from agora.llm.ports import LLMRequest, LLMResponse
from agora.orchestration.event_bus import EventBus
from agora.orchestration.fact_check import (
  RoundFactCheckStage,
  fact_check_applies,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import RoundVerificationStatus
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import (
  PARTY_A,
  PARTY_B,
  PROGRAM_A,
  Env,
)
from tests.orchestration.test_runner import run_until

env = documentary.env

_CLAIM_REF = re.compile(r'<afirmacion ref="(A\d+)"')
_OWN_FRAGMENTS = re.compile(r'<fragmentos ref="(A\d+)">([^<]*)</fragmentos>')


def fact_check_requests(llm: FakeLLM) -> list[LLMRequest]:
  return [
    r for r in llm.requests if r.metadata.get('purpose') in FACT_CHECK_PURPOSES
  ]


def speaker_requests(llm: FakeLLM, round_number: int) -> list[LLMRequest]:
  return [
    r
    for r in llm.requests
    if r.metadata.get('purpose') == 'intervention'
    and r.metadata.get('round_number') == str(round_number)
  ]


def scripted_verdicts(
  content: str, status: str = 'contradicted', relation: str = 'contradicts'
) -> str:
  """A scripted verifier reply: every claim of the request gets `status`,
  citing each of its own passages (`<fragmentos>`) with `relation`. Only
  the target party's passages stay decisive; the others become context."""
  verdicts = [
    {
      'claim_ref': ref,
      'status': status,
      'explanation': 'Los fragmentos lo deciden.',
      'uncertainty': 'low',
      'evidence': [
        {'marker': marker.strip(), 'relation': relation}
        for marker in markers.split(',')
        if marker.strip()
      ],
    }
    for ref, markers in _OWN_FRAGMENTS.findall(content)
  ]
  return json.dumps({'verdicts': verdicts})


def contradicting_llm() -> FakeLLM:
  """Every extracted claim restates program A as party A's position and is
  contradicted by its passages: a scripted verdict the fake fact-checker
  never gives. A position, not a factual claim: a program proves what a
  party proposes, never a fact (brief §8)."""
  debate = SpanishDebateResponder()

  def respond(request: LLMRequest) -> str:
    purpose = request.metadata.get('purpose')
    if purpose == 'claim_extraction':
      data = json.loads(debate(request))
      for claim in data['claims']:
        claim.update(
          kind='party_position', text=PROGRAM_A, target_party_id=PARTY_A
        )
      return json.dumps(data, ensure_ascii=False)
    if purpose == 'fact_check':
      return scripted_verdicts(request.messages[-1].content)
    return debate(request)

  return FakeLLM(responder=respond)


def with_fact_check(answer: Callable[[LLMRequest], str]) -> FakeLLM:
  debate = SpanishDebateResponder()

  def respond(request: LLMRequest) -> str:
    if request.metadata.get('purpose') in FACT_CHECK_PURPOSES:
      return answer(request)
    return debate(request)

  return FakeLLM(responder=respond)


class FailingVerifier(FakeLLM):
  """Debate turns work; every fact-check call fails at the provider."""

  async def complete(self, request: LLMRequest) -> LLMResponse:
    if request.metadata.get('purpose') in FACT_CHECK_PURPOSES:
      self.requests.append(request)
      raise LLMProviderError('fallo del proveedor', model='x')
    return await super().complete(request)


class BlockingVerifier(FakeLLM):
  """Debate turns work; the first fact-check call hangs until cancelled."""

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())
    self.entered = asyncio.Event()

  async def complete(self, request: LLMRequest) -> LLMResponse:
    if request.metadata.get('purpose') in FACT_CHECK_PURPOSES:
      self.entered.set()
      await asyncio.Event().wait()
    return await super().complete(request)


def verifications(env: Env) -> SqliteVerificationRepository:
  return SqliteVerificationRepository(env.conn)


async def test_every_round_is_verified_before_the_next_and_the_end(
  env: Env,
) -> None:
  await env.create()
  llm = documentary.fake_llm()

  await env.run(llm, env.provider, rounds=2)

  rounds = await verifications(env).list_rounds('d1')
  assert [(r.round_number, r.status) for r in rounds] == [
    (1, RoundVerificationStatus.COMPLETED),
    (2, RoundVerificationStatus.COMPLETED),
  ]
  extraction = [
    r for r in llm.requests if r.metadata.get('purpose') == 'claim_extraction'
  ]
  assert [r.metadata['round_number'] for r in extraction] == ['1', '2']
  assert all(r.metadata['agent_id'] == 'fact_checker' for r in extraction)
  kinds = [
    (e.type, e.payload.get('round_number'))
    for e in env.bus.events
    if e.type in ('round.started', 'round.completed', 'round.verified')
  ]
  assert kinds == [
    ('round.started', 1),
    ('round.completed', 1),
    ('round.verified', 1),
    ('round.started', 2),
    ('round.completed', 2),
    ('round.verified', 2),
    # The helper stops the debate as round 3 starts.
    ('round.started', 3),
    ('round.completed', 3),
  ]
  # The last round is verified before the debate finishes.
  last_verified = env.bus.events.index(env.bus.of_type('round.verified')[-1])
  finished = env.bus.events.index(env.bus.of_type('debate.status')[-1])
  assert last_verified < finished
  payload = env.bus.of_type('round.verified')[0].payload
  claims = await verifications(env).list_claims('d1', round_number=1)
  assert payload['status'] == 'completed'
  assert payload['claim_count'] == len(claims) > 0
  assert [f['claim_id'] for f in payload['findings']] == [
    c.claim.id for c in claims
  ]
  assert payload['cost_eur'] == '0'


def test_fact_check_follows_only_fact_check_enabled() -> None:
  # Every debate is documentary: no mode exempts a round.
  def debate(**config: Any) -> Debate:
    return Debate(
      id='d1',
      topic='Tema',
      party_ids=(PARTY_A, PARTY_B),
      config=DebateConfig.model_validate(config),
    )

  assert fact_check_applies(debate()) is True
  assert fact_check_applies(debate(grounding_mode='simulation')) is True
  assert fact_check_applies(debate(fact_check_enabled=False)) is False


async def test_disabled_fact_check_is_not_applicable(env: Env) -> None:
  await env.create(fact_check_enabled=False)
  llm = documentary.fake_llm()

  await env.run(llm, env.provider)

  [verification] = await verifications(env).list_rounds('d1')
  assert verification.status is RoundVerificationStatus.NOT_APPLICABLE
  assert fact_check_requests(llm) == []


async def test_verification_costs_are_metered_and_counted(env: Env) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={'fake_price_usd_per_1k_tokens': Decimal('0.01')}
  )
  await env.create(max_cost_eur=Decimal('5'))
  llm = documentary.fake_llm()

  await env.run(llm, env.provider)

  records = await SqliteCostRepository(env.conn).list_for_debate('d1')
  checks = [r for r in records if r.agent_id == 'fact_checker']
  assert {r.purpose for r in checks} <= set(FACT_CHECK_PURPOSES)
  assert len(checks) == len(fact_check_requests(llm)) >= 1
  assert all(r.round_number == 1 and r.cost_eur > 0 for r in checks)
  [verification] = await verifications(env).list_rounds('d1')
  assert verification.cost_eur == sum((r.cost_eur for r in checks), Decimal(0))
  total = await SqliteCostRepository(env.conn).total_for_debate('d1')
  assert total == sum((r.cost_eur for r in records), Decimal(0))
  assert total > sum(
    (r.cost_eur for r in records if r.agent_id != 'fact_checker'),
    Decimal(0),
  )


async def test_budget_refusal_during_verification_awaits_a_decision(
  env: Env,
) -> None:
  settings = env.runner_args['settings']
  env.runner_args['settings'] = settings.model_copy(
    update={
      'fact_check_model': 'fake/checker',
      'price_overrides_usd_per_1k_tokens': {
        'fake/checker': (Decimal('1000'), Decimal('1000'))
      },
    }
  )
  await env.create()
  llm = documentary.fake_llm()
  runner = env.runner(llm, env.provider)

  await runner.start('d1')
  await run_until(env, runner, rounds=2)

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.AWAITING_VERIFICATION
  assert debate.status_reason == 'verification_failed'
  # Refused before the provider was called; round 2 never started.
  assert fact_check_requests(llm) == []
  assert speaker_requests(llm, 2) == []
  [verification] = await verifications(env).list_rounds('d1')
  assert verification.status is RoundVerificationStatus.PAUSED
  assert verification.error == 'budget'
  assert verification.cost_eur == 0
  assert env.bus.of_type('round.verified')[-1].payload['status'] == 'paused'
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [(r.number, r.status) for r in rounds] == [(1, RoundStatus.COMPLETED)]
  error = env.bus.of_type('error')[-1].payload
  assert error['code'] == 'verification_failed'
  assert (error['round_number'], error['error']) == (1, 'budget')
  assert 'presupuesto' in error['message']


async def test_cancel_during_verification_stops_the_debate(env: Env) -> None:
  await env.create()
  llm = BlockingVerifier()
  runner = env.runner(llm, env.provider)

  await runner.start('d1')
  await asyncio.wait_for(llm.entered.wait(), timeout=10)
  assert await runner.stop('d1')

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.STOPPED
  assert debate.status_reason == 'moderator_stop'
  [verification] = await verifications(env).list_rounds('d1')
  assert verification.status is RoundVerificationStatus.CANCELLED
  assert verification.completed_at is not None
  assert env.bus.of_type('round.verified')[-1].payload['status'] == (
    'cancelled'
  )
  # The ended round stays completed; the cancelled call is in the ledger.
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [r.status for r in rounds] == [RoundStatus.COMPLETED]
  records = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert [
    r.accounting_status for r in records if r.agent_id == 'fact_checker'
  ] == ['incomplete']


async def run_until_settled(env: Env, llm: FakeLLM) -> DebateStatus:
  runner = env.runner(llm, env.provider)
  await runner.start('d1')
  await run_until(env, runner, rounds=1)
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  return debate.status


async def test_verifier_failure_pauses_the_debate_before_the_next_round(
  env: Env,
) -> None:
  await env.create()
  llm = FailingVerifier(responder=SpanishDebateResponder())

  status = await run_until_settled(env, llm)

  assert status is DebateStatus.AWAITING_VERIFICATION
  [verification] = await verifications(env).list_rounds('d1')
  assert verification.status is RoundVerificationStatus.FAILED
  assert verification.error == (
    'llm_error: claim_extraction (LLMProviderError)'
  )
  assert await verifications(env).list_claims('d1') == []
  # Round 2 never started; interventions and costs are kept.
  assert speaker_requests(llm, 2) == []
  rounds = await SqliteRoundRepository(env.conn).list_rounds('d1')
  assert [(r.number, r.status) for r in rounds] == [(1, RoundStatus.COMPLETED)]
  assert await SqliteDebateRepository(env.conn).list_interventions('d1')
  payloads = [e.payload for e in env.bus.of_type('round.verified')]
  assert [p['status'] for p in payloads] == ['failed']
  error = env.bus.of_type('error')[-1].payload
  assert error['code'] == 'verification_failed'
  assert error['round_number'] == 1
  assert error['error'] == verification.error
  last_status = env.bus.of_type('debate.status')[-1].payload
  assert last_status['status'] == 'awaiting_verification'


async def test_invalid_verifier_output_awaits_a_decision(env: Env) -> None:
  await env.create()
  llm = with_fact_check(lambda request: 'esto no es JSON')

  status = await run_until_settled(env, llm)

  # Even the last round never finishes the debate silently.
  assert status is DebateStatus.AWAITING_VERIFICATION
  [verification] = await verifications(env).list_rounds('d1')
  assert verification.status is RoundVerificationStatus.FAILED
  assert verification.error == 'invalid_output: claim_extraction'


async def test_the_debate_flag_without_the_capability_stays_local(
  env: Env,
) -> None:
  # The API refuses the flag while no search provider is configured; a
  # debate stored with it still never reaches a non-local source: no
  # search object is built and the round is verified locally.
  await env.create(web_search_enabled=True)
  llm = documentary.fake_llm()

  await env.run(llm, env.provider)

  [verification, *_] = await verifications(env).list_rounds('d1')
  assert verification.status is RoundVerificationStatus.COMPLETED
  assert verification.error is None


async def test_contradicted_findings_reach_the_next_round(env: Env) -> None:
  await env.create()
  llm = contradicting_llm()

  interventions = await env.run(llm, env.provider, rounds=2)

  claims = await verifications(env).list_claims('d1', round_number=1)
  assert claims
  assert all(
    c.verdict is not None and c.verdict.status.value == 'contradicted'
    for c in claims
  )
  for request in speaker_requests(llm, 1):
    assert 'Verificación independiente' not in request.messages[-1].content
  contradicted = {c.claim.speaker_id for c in claims}
  round_two = speaker_requests(llm, 2)
  assert round_two
  first_turns: dict[str, str] = {}
  for request in round_two:
    system, prompt = (m.content for m in request.messages)
    assert 'Verificación independiente acumulada' in prompt
    assert '\u27e6METADATOS\u27e7{"correcciones":' in system
    assert '«Evidencia insuficiente» no confirma ni refuta' in system
    first_turns.setdefault(request.metadata['agent_id'], prompt)
    # Markers inside quoted claims are neutralized.
    assert '[E1]' not in prompt
  for speaker, prompt in first_turns.items():
    own = re.search(
      r'^- \[V-[0-9a-f]+\] Tu afirmación \(ronda 1\) — '
      r'Contradicha:',
      prompt,
      re.M,
    )
    assert (own is not None) is (speaker in contradicted)
  first_reply: dict[str, str] = {}
  for i in interventions:
    if i.round_number == 2:
      first_reply.setdefault(i.speaker_id, i.content)
  for speaker in contradicted & {PARTY_A, PARTY_B}:
    # The metadata block is internal: only the correction is shown.
    assert first_reply[speaker].startswith(RECTIFICATION_SENTENCE)
    assert '\u27e6' not in first_reply[speaker]
    assert 'correcciones' not in first_reply[speaker]
  # Past interventions are never rewritten.
  stored = {c.claim.intervention_id for c in claims}
  assert all(
    RECTIFICATION_SENTENCE not in i.content
    for i in interventions
    if i.id in stored
  )


async def test_a_settled_round_is_not_verified_again(env: Env) -> None:
  await env.create()
  llm = documentary.fake_llm()
  await env.run(llm, env.provider)
  calls = len(fact_check_requests(llm))
  events = len(env.bus.of_type('round.verified'))
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  participants = await SqlitePersonaRepository(env.conn).list_participants_for(
    debate.party_ids
  )
  bus = EventBus()
  published: list[Any] = []
  original = bus.publish

  async def record(*args: Any, **kwargs: Any) -> Any:
    published.append(args)
    return await original(*args, **kwargs)

  bus.publish = record  # type: ignore[method-assign]
  stage = RoundFactCheckStage(
    llm=llm,
    verifications=verifications(env),
    documents=SqliteDocumentRepository(env.conn),
    costs=SqliteCostRepository(env.conn),
    sink=bus,
    retrieval=env.provider,
    model='fake/debate',
  )

  again = await stage.run(
    debate=debate,
    participants=participants,
    round_number=1,
    interventions=await SqliteDebateRepository(env.conn).list_interventions(
      'd1'
    ),
  )

  assert again is None
  assert published == []
  assert len(fact_check_requests(llm)) == calls
  assert len(env.bus.of_type('round.verified')) == events
