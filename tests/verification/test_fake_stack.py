"""End to end over the default fake responder (no scripted replies)."""

from tests.verification.conftest import (
  DEBATE,
  PARTICIPANTS,
  Env,
  intervention,
)

from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.verification.models import VerificationStatus


async def test_default_fake_stack_verifies_a_round(env: Env) -> None:
  env.corpus.add(
    'doc-pfn', 'Proponemos ampliar las becas universitarias.', party_id='pfn'
  )
  env.corpus.add(
    'doc-ref',
    'La estadística oficial indica que el paro bajó un 3 % en 2024.',
    party_id=None,
    source_type='reference',
  )
  items = await env.store(
    intervention(
      'i1',
      'pfn',
      'Gracias. Proponemos ampliar las becas universitarias. '
      'El paro bajó un 3 % en 2024.',
      sequence=1,
    ),
    intervention(
      'i2', 'ufs', 'Las pensiones subieron un 9 % en 2023.', sequence=2
    ),
  )
  llm = FakeLLM(responder=SpanishDebateResponder())

  result = await env.checker(llm).verify_round(
    debate_id=DEBATE,
    round_number=1,
    question='¿Cómo crear empleo?',
    interventions=items,
    participants=PARTICIPANTS,
  )

  assert [
    (c.claim.kind.value, c.verdict.status if c.verdict else None)
    for c in result.claims
  ] == [
    ('party_position', VerificationStatus.SUPPORTED),
    ('factual', VerificationStatus.SUPPORTED),
    ('factual', VerificationStatus.INSUFFICIENT_EVIDENCE),
  ]
  assert len(llm.requests) == 2
