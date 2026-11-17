"""Spanish prompts for debate interventions.

Debate mode is a simulation without documentary verification: the prompts
forbid inventing data, figures, quotes, sources or official positions,
require acknowledging uncertainty and separating facts from opinions, and
never ask for citations. Participants are listed as `@ACRONYM` so speakers
(and the fake responder) know how to address each other.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from agora.debate.models import Intervention
from agora.llm.ports import ChatMessage
from agora.personas.models import Participant

SIMULATION_NOTICE = (
  'Esto es una simulación de debate sin verificación documental: no '
  'dispones de programas electorales, documentos ni fuentes, y los '
  'partidos y portavoces son ficticios.'
)


@dataclass(frozen=True)
class TurnContext:
  """What kind of turn the speaker takes.

  `addressed_by` is the participant whose mention the speaker is replying
  to, if any.
  """

  round_number: int
  is_opening: bool
  addressed_by: Participant | None = None


def build_system_prompt(
  speaker: Participant,
  participants: Sequence[Participant],
  *,
  max_words: int,
) -> str:
  party = speaker.party
  spokesperson = speaker.spokesperson
  traits = ', '.join(spokesperson.rhetorical_traits) or 'sin rasgos definidos'
  roster = '\n'.join(
    f'- @{p.party.acronym} — {p.party.name}' for p in participants
  )
  description = party.description or 'Sin descripción adicional.'
  return '\n\n'.join(
    (
      f'Eres {spokesperson.display_name}, portavoz ficticio del partido '
      f'ficticio {party.name} ({party.acronym}) en un debate político en '
      f'español. {description}',
      f'Estilo de comunicación: {spokesperson.communication_style}\n'
      f'Rasgos retóricos: {traits}.',
      'Reglas:\n'
      f'- {SIMULATION_NOTICE}\n'
      '- No inventes datos, cifras, citas textuales, fuentes ni posiciones '
      'oficiales de ningún partido.\n'
      '- Si no estás seguro de algo, reconoce la incertidumbre de forma '
      'explícita.\n'
      '- Distingue con claridad los hechos de las opiniones.\n'
      '- Acepta las críticas válidas de los demás participantes.\n'
      '- No incluyas citas bibliográficas, referencias ni enlaces.\n'
      f'- Responde con un máximo de {max_words} palabras.\n'
      '- Puedes dirigirte a otro participante escribiendo @ seguido de su '
      'sigla.',
      f'Participantes del debate:\n{roster}',
    )
  )


def build_user_prompt(
  question: str,
  speaker: Participant,
  participants: Sequence[Participant],
  recent: Sequence[Intervention],
  turn: TurnContext,
) -> str:
  acronyms = {p.party.id: p.party.acronym for p in participants}
  sections = [f'Pregunta inicial del debate: {question}']
  if recent:
    history = '\n\n'.join(
      f'[{acronyms.get(i.speaker_id, i.speaker_id)}] {i.content}'
      for i in recent
    )
    sections.append(f'Intervenciones recientes:\n{history}')
  sections.append(_turn_instruction(speaker, turn))
  return '\n\n'.join(sections)


def build_intervention_messages(
  *,
  question: str,
  speaker: Participant,
  participants: Sequence[Participant],
  recent: Sequence[Intervention],
  turn: TurnContext,
  max_words: int,
) -> tuple[ChatMessage, ChatMessage]:
  """System and user messages for the next intervention of `speaker`."""
  return (
    ChatMessage(
      role='system',
      content=build_system_prompt(speaker, participants, max_words=max_words),
    ),
    ChatMessage(
      role='user',
      content=build_user_prompt(question, speaker, participants, recent, turn),
    ),
  )


def _turn_instruction(speaker: Participant, turn: TurnContext) -> str:
  name = speaker.party.name
  if turn.is_opening:
    return (
      f'Ronda {turn.round_number}. Es tu turno de apertura: presenta la '
      f'postura de {name} sobre la pregunta inicial.'
    )
  if turn.addressed_by is not None:
    other = turn.addressed_by
    return (
      f'Ronda {turn.round_number}. {other.spokesperson.display_name} '
      f'(@{other.party.acronym}) se ha dirigido a ti: responde a su '
      'intervención y continúa el debate.'
    )
  return (
    f'Ronda {turn.round_number}. Es tu turno: responde a las '
    'intervenciones recientes y defiende la postura de tu partido.'
  )
