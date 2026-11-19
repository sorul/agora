"""Moderator input: message / topic payloads and transcript rules.

The payload of a `moderator_message` or `change_topic` command is
validated here (Spanish messages, raised as
`ModeratorInputRejectedError('invalid_payload', …)`); the debate-aware
checks (recipient, referenced intervention, status) belong to the
runner. Every rule below is a pure function of the persisted transcript,
so a resumed or relaunched run derives the same answer:

- `current_topic`: the content of the latest `topic_change` row, or the
  debate's initial topic.
- `pending_directive`: the latest moderator message addressed to one
  participating party that has not spoken after it (scanning back, an
  answered one is skipped, so an older unanswered question surfaces once
  the newer one is answered). Messages to every party never direct a
  turn. Only persisted party turns count as an answer.
- `pending_message_for`: the same, restricted to one party.

A debate run no longer schedules from these two transcript rules: it
reads the `directed_questions` table (see `agora.debate.questions` and
`orchestration.directed_questions`), which keeps the same latest-first
order but lets one turn answer only one question. They remain the
fallback without a question repository.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from agora.debate.errors import ModeratorInputRejectedError
from agora.debate.models import (
  Intervention,
  InterventionKind,
  ModeratorMessageKind,
)

MESSAGE_MAX_CHARS = 2000
# Same bound as the initial question of a debate (`DebateCreateIn`).
TOPIC_MAX_CHARS = 2000
REFERENCE_MAX_CHARS = 64

_KINDS = ', '.join(f'«{k.value}»' for k in ModeratorMessageKind)


@dataclass(frozen=True)
class ModeratorInput:
  """A validated moderator message or topic change, before it gets its
  debate position (round, sequence)."""

  kind: InterventionKind
  content: str
  addressed_to: str | None = None
  message_kind: ModeratorMessageKind | None = None
  refers_to_intervention_id: str | None = None


def _reject(message: str) -> ModeratorInputRejectedError:
  return ModeratorInputRejectedError('invalid_payload', message)


def _text(value: Any, *, label: str, limit: int) -> str:
  if not isinstance(value, str) or not value.strip():
    raise _reject(f'{label} no puede estar vacío.')
  text = value.strip()
  if len(text) > limit:
    raise _reject(f'{label} no puede superar los {limit} caracteres.')
  return text


def _optional_id(value: Any, *, message: str) -> str | None:
  if value is None:
    return None
  if (
    not isinstance(value, str)
    or not value.strip()
    or len(value.strip()) > REFERENCE_MAX_CHARS
  ):
    raise _reject(message)
  return value.strip()


def parse_moderator_message(payload: dict[str, Any]) -> ModeratorInput:
  """`{text, addressed_to?, message_kind?, refers_to_intervention_id?}`;
  `message_kind` defaults to `question`."""
  text = _text(
    payload.get('text'),
    label='El mensaje del moderador',
    limit=MESSAGE_MAX_CHARS,
  )
  addressed_to = _optional_id(
    payload.get('addressed_to'),
    message='El destinatario debe ser el identificador de un partido.',
  )
  raw_kind = payload.get('message_kind', ModeratorMessageKind.QUESTION.value)
  try:
    kind = ModeratorMessageKind(raw_kind)
  except ValueError:
    raise _reject(f'Tipo de mensaje no válido: se espera {_KINDS}.') from None
  refers_to = _optional_id(
    payload.get('refers_to_intervention_id'),
    message='La intervención referida no es válida.',
  )
  return ModeratorInput(
    kind=InterventionKind.MODERATOR,
    content=text,
    addressed_to=addressed_to,
    message_kind=kind,
    refers_to_intervention_id=refers_to,
  )


def parse_topic_change(payload: dict[str, Any]) -> ModeratorInput:
  """`{topic}`: the new topic of the debate."""
  topic = _text(
    payload.get('topic'), label='El nuevo tema', limit=TOPIC_MAX_CHARS
  )
  return ModeratorInput(kind=InterventionKind.TOPIC_CHANGE, content=topic)


def current_topic(initial: str, transcript: Sequence[Intervention]) -> str:
  for intervention in reversed(transcript):
    if intervention.kind is InterventionKind.TOPIC_CHANGE:
      return intervention.content
  return initial


def pending_directive(
  transcript: Sequence[Intervention], party_ids: Collection[str]
) -> Intervention | None:
  """The latest unanswered message addressed to one party (see the
  module doc)."""
  spoke: set[str] = set()
  for intervention in reversed(transcript):
    if intervention.is_party_turn:
      spoke.add(intervention.speaker_id)
      continue
    target = _target(intervention)
    if target is not None and target in party_ids and target not in spoke:
      return intervention
  return None


def pending_message_for(
  transcript: Sequence[Intervention], party_id: str
) -> Intervention | None:
  """The latest message addressed to `party_id` it has not answered."""
  for intervention in reversed(transcript):
    if intervention.is_party_turn:
      if intervention.speaker_id == party_id:
        return None
      continue
    if _target(intervention) == party_id:
      return intervention
  return None


def _target(intervention: Intervention) -> str | None:
  if intervention.kind is not InterventionKind.MODERATOR:
    return None
  return intervention.addressed_to[0] if intervention.addressed_to else None
