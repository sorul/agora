from agora.debate.models import Intervention, InterventionKind
from agora.orchestration.prompts import (
  TurnContext,
  build_intervention_messages,
)
from agora.personas.seed import load_fictional_personas

PERSONAS = load_fictional_personas()


def test_system_prompt_frames_a_simulation_without_citations() -> None:
  system, user = build_intervention_messages(
    question='¿Cómo mejorar el transporte público?',
    speaker=PERSONAS[0],
    participants=PERSONAS,
    recent=(),
    turn=TurnContext(round_number=1, is_opening=True),
    max_words=120,
  )

  assert system.role == 'system'
  text = system.content
  assert 'simulación de debate sin verificación documental' in text
  assert 'No inventes datos, cifras, citas textuales, fuentes' in text
  assert 'reconoce la incertidumbre' in text
  assert 'hechos de las opiniones' in text
  assert 'máximo de 120 palabras' in text
  assert 'No incluyas citas bibliográficas' in text
  for persona in PERSONAS:
    assert f'@{persona.party.acronym} — {persona.party.name}' in text
  assert PERSONAS[0].spokesperson.display_name in text
  assert PERSONAS[0].spokesperson.communication_style in text
  lowered = (text + user.content).lower()
  for request in ('cita la fuente', 'cita las fuentes', 'incluye referencias'):
    assert request not in lowered
  assert '¿Cómo mejorar el transporte público?' in user.content
  assert 'apertura' in user.content


def test_user_prompt_lists_recent_interventions_and_the_mention() -> None:
  recent = (
    Intervention(
      id='i1',
      debate_id='d1',
      round_number=1,
      sequence=1,
      speaker_id=PERSONAS[1].party.id,
      kind=InterventionKind.OPENING,
      content='Pregunto a @PFN: ¿qué plazo concreto propone?',
    ),
  )

  _, user = build_intervention_messages(
    question='¿Qué hacemos con la vivienda?',
    speaker=PERSONAS[0],
    participants=PERSONAS,
    recent=recent,
    turn=TurnContext(
      round_number=1, is_opening=False, addressed_by=PERSONAS[1]
    ),
    max_words=80,
  )

  acronym = PERSONAS[1].party.acronym
  assert f'[{acronym}] Pregunto a @PFN' in user.content
  assert f'(@{acronym}) se ha dirigido a ti' in user.content
