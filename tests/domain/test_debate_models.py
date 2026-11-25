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
  Round,
  RoundStatus,
)
from agora.knowledge.models import Citation


def make_debate(**overrides: object) -> Debate:
  data: dict[str, object] = {
    'id': 'debate-1',
    'topic': 'Vivienda',
    'party_ids': ('pfn', 'ufs'),
  }
  data.update(overrides)
  return Debate.model_validate(data)


def test_debate_config_defaults() -> None:
  config = DebateConfig()

  assert not hasattr(config, 'rounds')
  assert not hasattr(config, 'max_interventions_per_round')
  assert config.max_words_per_intervention == 300
  assert config.grounding_mode == 'simulation'
  assert config.parallel_openings is True
  assert config.web_search_enabled is False
  assert config.memory_recent_interventions == 10
  assert config.memory_summary_enabled is True
  assert config.max_cost_eur == Decimal('1.0')


@pytest.mark.parametrize(
  ('field', 'value'),
  [
    ('max_words_per_intervention', 19),
    ('max_words_per_intervention', 2001),
    ('grounding_mode', 'documental'),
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
  assert debate.status_reason is None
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
  'party_ids', [(), ('pfn',), ('pfn', 'pfn')], ids=['none', 'one', 'dup']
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
    chunk_id='doc-1:0000',
    filename='pfn.pdf',
    page=3,
    section='Vivienda',
    excerpt='...',
  )

  intervention = Intervention(
    id='i-1',
    debate_id='debate-1',
    round_number=1,
    sequence=0,
    speaker_id='pfn',
    kind=InterventionKind.REPLY,
    content='Texto',
    addressed_to=('ufs',),
    citations=(citation,),
  )

  assert intervention.citations == (citation,)
  assert intervention.addressed_to == ('ufs',)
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
      speaker_id='pfn',
      kind=InterventionKind.OPENING,
      content='Texto',
    )


def test_old_config_json_with_token_limit_is_ignored() -> None:
  config = DebateConfig.model_validate_json(
    '{"max_words_per_intervention": 120, "max_intervention_tokens": 400}'
  )

  assert config.max_words_per_intervention == 120


def test_stored_configs_with_the_retired_round_limits_still_load() -> None:
  # `rounds` and `max_interventions_per_round` were removed: the
  # moderator ends rounds now. Stored configs keep both keys.
  config = DebateConfig.model_validate_json(
    '{"rounds": 2, "max_interventions_per_round": 6,'
    ' "max_words_per_intervention": 120}'
  )

  assert config.max_words_per_intervention == 120
  assert 'rounds' not in config.model_dump()
  assert 'max_interventions_per_round' not in config.model_dump()


def test_debate_status_includes_failed_and_reason() -> None:
  debate = make_debate(status=DebateStatus.FAILED, status_reason='boom')

  assert debate.status.value == 'failed'
  assert debate.status_reason == 'boom'


def test_round_defaults_and_validation() -> None:
  round_ = Round(debate_id='debate-1', number=1)

  assert round_.status is RoundStatus.RUNNING
  assert round_.ended_at is None
  assert round_.started_at.tzinfo is UTC
  assert {status.value for status in RoundStatus} == {
    'running',
    'completed',
    'cancelled',
  }
  with pytest.raises(ValidationError):
    Round(debate_id='debate-1', number=0)


def test_debate_config_accepts_documentary_mode() -> None:
  assert DebateConfig(grounding_mode='documentary').grounding_mode == (
    'documentary'
  )


def test_configs_stored_without_grounding_mode_stay_simulation() -> None:
  # The documentary default belongs to the API creation layer only.
  config = DebateConfig.model_validate_json('{"rounds": 2}')

  assert config.grounding_mode == 'simulation'


def test_configs_stored_before_fact_checking_enable_it() -> None:
  stored = '{"rounds": 2, "grounding_mode": "documentary"}'

  config = DebateConfig.model_validate_json(stored)

  assert config.fact_check_enabled is True
  assert DebateConfig(fact_check_enabled=False).fact_check_enabled is False
