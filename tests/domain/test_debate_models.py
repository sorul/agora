from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.knowledge.models import Citation


def make_debate(**overrides: object) -> Debate:
  data: dict[str, object] = {
    'id': 'debate-1',
    'topic': 'Vivienda',
    'party_ids': ('psoe', 'pp'),
  }
  data.update(overrides)
  return Debate.model_validate(data)


def test_debate_config_defaults() -> None:
  config = DebateConfig()

  assert config.rounds == 3
  assert config.max_interventions_per_round == 6
  assert config.max_intervention_tokens == 400
  assert config.parallel_openings is True
  assert config.web_search_enabled is False
  assert config.memory_recent_interventions == 10
  assert config.memory_summary_enabled is True
  assert config.max_cost_eur == Decimal('1.0')


@pytest.mark.parametrize(
  ('field', 'value'),
  [
    ('rounds', 0),
    ('max_interventions_per_round', 0),
    ('max_intervention_tokens', 49),
    ('memory_recent_interventions', 0),
    ('max_cost_eur', Decimal('0')),
    ('max_cost_eur', Decimal('-1')),
  ],
)
def test_debate_config_rejects_invalid_values(
  field: str, value: object
) -> None:
  with pytest.raises(ValidationError):
    DebateConfig.model_validate({field: value})


def test_debate_defaults() -> None:
  debate = make_debate()

  assert debate.status is DebateStatus.CREATED
  assert debate.config == DebateConfig()
  assert debate.created_at.tzinfo is not None
  assert debate.created_at.utcoffset() == timedelta(0)


def test_debate_normalizes_created_at_to_utc() -> None:
  madrid = timezone(timedelta(hours=2))
  local = datetime(2026, 6, 1, 12, 0, tzinfo=madrid)

  debate = make_debate(created_at=local)

  assert debate.created_at == local
  assert debate.created_at.tzinfo is UTC


def test_debate_rejects_naive_created_at() -> None:
  with pytest.raises(ValidationError):
    make_debate(created_at=datetime(2026, 6, 1, 12, 0))


@pytest.mark.parametrize(
  'party_ids', [(), ('psoe',), ('psoe', 'psoe')], ids=['none', 'one', 'dup']
)
def test_debate_requires_two_unique_parties(party_ids: tuple[str, ...]) -> None:
  with pytest.raises(ValidationError):
    make_debate(party_ids=party_ids)


@pytest.mark.parametrize('topic', ['', '   '])
def test_debate_rejects_blank_topic(topic: str) -> None:
  with pytest.raises(ValidationError):
    make_debate(topic=topic)


def test_debate_is_frozen() -> None:
  debate = make_debate()

  with pytest.raises(ValidationError):
    debate.topic = 'Otro'  # type: ignore[misc]


def test_intervention_holds_citations_and_addressees() -> None:
  citation = Citation(
    document_id='doc-1',
    source_path='programas/psoe.pdf',
    page=3,
    section='Vivienda',
    excerpt='...',
  )

  intervention = Intervention(
    id='i-1',
    debate_id='debate-1',
    round_number=1,
    sequence=0,
    speaker_id='psoe',
    kind=InterventionKind.REPLY,
    content='Texto',
    addressed_to=('pp',),
    citations=(citation,),
  )

  assert intervention.citations == (citation,)
  assert intervention.addressed_to == ('pp',)
  assert intervention.created_at.tzinfo is UTC


@pytest.mark.parametrize(('round_number', 'sequence'), [(-1, 0), (0, -1)])
def test_intervention_rejects_negative_positions(
  round_number: int, sequence: int
) -> None:
  with pytest.raises(ValidationError):
    Intervention(
      id='i-1',
      debate_id='debate-1',
      round_number=round_number,
      sequence=sequence,
      speaker_id='psoe',
      kind=InterventionKind.OPENING,
      content='Texto',
    )
