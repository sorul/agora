from datetime import UTC
from decimal import Decimal

import pytest
from pydantic import ValidationError

from agora.billing.models import CostRecord, TokenUsage
from agora.knowledge.models import Citation
from agora.personas.models import Party, Spokesperson
from agora.verification.models import Claim, ClaimStatus


def test_citation_page_must_be_positive_when_present() -> None:
  Citation(
    document_id='d', chunk_id='d:0000', filename='p.pdf', page=None, excerpt='x'
  )

  with pytest.raises(ValidationError):
    Citation(
      document_id='d', chunk_id='d:0000', filename='p.pdf', page=0, excerpt='x'
    )


def test_spokesperson_belongs_to_party() -> None:
  party = Party(
    id='pfn',
    name='Partido Ficticio del Norte',
    acronym='PFN',
    description='Datos de prueba ficticios.',
  )
  spokesperson = Spokesperson(
    id='sp-pfn',
    party_id=party.id,
    display_name='Portavoz ficticia',
    communication_style='Didáctica',
    rhetorical_traits=('datos', 'empatía'),
  )

  assert spokesperson.party_id == 'pfn'
  assert spokesperson.model is None
  assert party.is_fictional is True
  with pytest.raises(ValidationError):
    spokesperson.display_name = 'Otro'  # type: ignore[misc]


def test_claim_status_values() -> None:
  claim = Claim(
    id='c-1',
    intervention_id='i-1',
    text='El paro bajó',
    status=ClaimStatus.UNVERIFIABLE,
    rationale='Sin evidencia en el corpus',
  )

  assert claim.citations == ()
  assert {status.value for status in ClaimStatus} == {
    'verified',
    'refuted',
    'unverifiable',
  }


def test_token_usage_total_and_validation() -> None:
  usage = TokenUsage(prompt_tokens=10, completion_tokens=5)

  assert usage.total_tokens == 15
  with pytest.raises(ValidationError):
    TokenUsage(prompt_tokens=-1, completion_tokens=0)


def test_cost_record_keeps_decimal_and_rejects_negative_cost() -> None:
  usage = TokenUsage(prompt_tokens=1, completion_tokens=1)
  record = CostRecord(
    debate_id='debate-1',
    agent_id='pfn',
    round_number=1,
    model='fake',
    usage=usage,
    cost_eur=Decimal('0.0012'),
    purpose='intervention',
    pricing_source='settings',
  )

  assert record.cost_eur == Decimal('0.0012')
  assert record.intervention_id is None
  assert record.estimated is False
  assert record.created_at.tzinfo is UTC
  with pytest.raises(ValidationError):
    CostRecord.model_validate(
      {**record.model_dump(), 'cost_eur': Decimal('-0.01')}
    )


@pytest.mark.parametrize(
  'acronym', ['P', 'pfn', 'ABCDEFGHIJK', 'P-F', '1P', 'D 21', 'Pp']
)
def test_party_acronym_is_an_uppercase_handle(acronym: str) -> None:
  with pytest.raises(ValidationError):
    Party(id='x', name='Partido Ficticio', acronym=acronym, description='')


@pytest.mark.parametrize('acronym', ['PP', 'D21', 'PODEMOS', 'ABCDEFGHIJ'])
def test_party_acronym_accepts_letters_then_digits(acronym: str) -> None:
  assert Party(id='x', name='Partido', acronym=acronym).acronym == acronym


def test_party_color_is_normalized_hex() -> None:
  party = Party(id='x', name='Partido', acronym='PP', color='#e30613')

  assert party.color == '#E30613'
  assert Party(id='x', name='Partido', acronym='PP').color is None


@pytest.mark.parametrize(
  'color', ['E30613', '#E3061', '#E306133', '#GG0613', 'red', '', '#e306 3']
)
def test_party_color_rejects_non_hex(color: str) -> None:
  with pytest.raises(ValidationError):
    Party(id='x', name='Partido', acronym='PP', color=color)
