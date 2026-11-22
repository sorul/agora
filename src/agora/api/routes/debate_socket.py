"""WebSocket `/ws/debates/{id}`: live debate events and moderator controls.

Every server message uses the envelope `{type, debate_id, intervention_id,
seq, payload}`. On connect the server loads the debate's durable `seq`
high water, subscribes to the event bus, then sends one
`debate.snapshot` (persisted state plus the partial text of the
intervention being streamed, if any: `live_intervention`, and every one
of them in `live_interventions`, several during parallel openings)
whose `seq` is the last event already reflected in it; live events
follow (all with a greater `seq`), minus intervention events already
covered by the snapshot. `seq` keeps growing across server restarts, so
the snapshot cursor after a restart is greater than or equal to every
`seq` sent before it. Replies to this
connection only (errors about client messages) carry `seq: null`.

Client messages are JSON objects whose `type` is `start`, `stop`,
`retry_verification` or `skip_verification`. The last two are the
moderator's decision on an `awaiting_verification` debate (retry the
failed round verification, or continue without it); in any other status
they answer `not_awaiting_verification`. `stop` also ends a debate that
waits for the moderator without a task (`paused`,
`awaiting_verification`, `interrupted`). Disconnecting only unsubscribes;
the debate keeps running, and a command already received still settles
(a resent `command_id` replays its outcome).

Command protocol (see `orchestration.commands`): a message may also carry
`command_id` (1-64 characters of `[A-Za-z0-9_-]`), an optional `payload`
object and an optional `expected_status`. A command with an id is
answered to this connection only, after its effect is persisted, with
`command.accepted {command_id, type}` or `command.rejected {command_id,
type, code, message}` (`seq: null`); a duplicate id replays the stored
answer without applying the command again.

`moderator_message` (payload `text`, optional `addressed_to` party id,
`message_kind` `question` (default) | `clarification` | `challenge` |
`instruction`, optional `refers_to_intervention_id`) and `change_topic`
(payload `topic`) add a moderator row to the transcript, announced as
`intervention.completed` and included in later snapshots (see
`DebateRunner.moderate`); rejections: `invalid_payload`,
`invalid_recipient`, `invalid_reference` and `not_running`. A message
to one party is a
directed question: snapshots list them (`directed_questions`) and every
change is broadcast as `question.updated`.

`set_budget` (payload `max_cost_eur`: a JSON number, finite, > 0, at
most 4 decimals, at most `Settings.max_budget_eur`) replaces the cost
limit in any non-terminal status, announced as `budget.updated` and
reflected in later snapshots (`costs`, `budget_changes`); it never
resumes the debate (see `DebateRunner.set_budget`). Snapshot `costs`
also carry `committed_eur` (the lower bound, live reservations included)
and `max_budget_cap_eur` (the upper bound). Rejections:
`invalid_payload`, `budget_below_committed` (the message states the
committed amount), `not_running` (terminal debate).

`end_round` (no payload) closes the current round (the question) on
demand, valid only while the debate is `running` or `paused` (else
`not_running`). Running: the turn in progress is cut and discarded, the
round completes with reason `moderator_ended`, its verification runs and
the next round starts. Paused: the open round completes at once
(`round.completed` with the same reason), its verification runs right
away (`round.verified`) and the debate stays paused (reason
`moderator_ended`) without starting the next round: the moderator may
send `change_topic` and then `resume` starts the next round directly (see
`DebateRunner.end_round`). A round already ending or closed is accepted
without any change.

A malformed message with a valid id is rejected with `invalid_message`
and not recorded. Messages
without an id keep the legacy behavior: nothing on success, an `error`
envelope on rejection. Acks are not bus events: they answer one sender,
and every state change they confirm is already broadcast (with its
`seq`) as a `debate.status` event.
"""

import asyncio
import contextlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

from fastapi import APIRouter, WebSocket
from pydantic import ValidationError

from agora.api.queries import load_debate_detail
from agora.debate.commands import (
  COMMAND_ID_PATTERN,
  COMMAND_TYPES,
  CommandRecord,
  ModeratorCommand,
)
from agora.orchestration.commands import (
  REJECTION_MESSAGES,
  ModeratorCommandService,
)
from agora.orchestration.event_bus import EventBus, Subscription
from agora.orchestration.runner import DebateRunner

router = APIRouter()

NOT_FOUND_CLOSE_CODE = 4404
# Standard "try again later": the client fell behind and should reconnect.
DROPPED_CLOSE_CODE = 1013

Send = Callable[[dict[str, Any]], Awaitable[None]]


def _envelope(
  type: str,
  debate_id: str,
  payload: dict[str, Any],
  *,
  seq: int | None,
  intervention_id: str | None = None,
) -> dict[str, Any]:
  return {
    'type': type,
    'debate_id': debate_id,
    'intervention_id': intervention_id,
    'seq': seq,
    'payload': payload,
  }


def _error(debate_id: str, code: str) -> dict[str, Any]:
  return _envelope(
    'error',
    debate_id,
    {'code': code, 'message': REJECTION_MESSAGES[code]},
    seq=None,
  )


def _ack(record: CommandRecord) -> dict[str, Any]:
  payload: dict[str, Any] = {
    'command_id': record.command_id,
    'type': record.type,
  }
  if record.status == 'rejected':
    payload['code'] = record.code
    payload['message'] = record.message
  return _envelope(
    f'command.{record.status}', record.debate_id, payload, seq=None
  )


def _invalid(debate_id: str, invalid: '_Invalid') -> dict[str, Any]:
  if invalid.command_id is None:
    return _error(debate_id, 'invalid_message')
  return _envelope(
    'command.rejected',
    debate_id,
    {
      'command_id': invalid.command_id,
      'type': invalid.type,
      'code': 'invalid_message',
      'message': REJECTION_MESSAGES['invalid_message'],
    },
    seq=None,
  )


@router.websocket('/ws/debates/{debate_id}')
async def debate_socket(websocket: WebSocket, debate_id: str) -> None:
  state = websocket.app.state
  bus = cast(EventBus, state.event_bus)
  runner = cast(DebateRunner, state.runner)
  commands = cast(ModeratorCommandService, state.commands)
  await websocket.accept()
  lock = asyncio.Lock()

  async def send(message: dict[str, Any]) -> None:
    async with lock:
      await websocket.send_json(message)

  await bus.prepare(debate_id)
  async with bus.subscribe(debate_id) as subscription:
    # Read the in-memory cursor right after subscribing, before awaiting
    # anything: every later event is queued on the subscription.
    seq = bus.last_seq(debate_id)
    lives = [
      {**live.started_payload(), 'text': live.text}
      for live in runner.lives(debate_id)
    ]
    detail = await load_debate_detail(
      state.database,
      debate_id,
      live_committed_eur=runner.committed_eur(debate_id),
      max_budget_cap_eur=runner.max_budget_eur,
    )
    if detail is None:
      await send(_error(debate_id, 'debate_not_found'))
      await websocket.close(code=NOT_FOUND_CLOSE_CODE)
      return
    known = {i.id for i in detail.interventions}
    lives = [live for live in lives if live['intervention_id'] not in known]
    snapshot = detail.model_dump(mode='json')
    # `live_intervention`: the first (compatibility); `live_interventions`
    # (additive): all of them, several during parallel openings.
    snapshot['live_intervention'] = lives[0] if lives else None
    snapshot['live_interventions'] = lives
    await send(_envelope('debate.snapshot', debate_id, snapshot, seq=seq))

    forward = asyncio.create_task(_forward(subscription, send, known))
    receive = asyncio.create_task(
      _receive(websocket, send, commands, debate_id)
    )
    _, pending = await asyncio.wait(
      {forward, receive}, return_when=asyncio.FIRST_COMPLETED
    )
    for task in pending:
      task.cancel()
    for task in (forward, receive):
      with contextlib.suppress(asyncio.CancelledError, Exception):
        await task
  if subscription.dropped:
    with contextlib.suppress(Exception):
      await websocket.close(code=DROPPED_CLOSE_CODE)


async def _forward(
  subscription: Subscription, send: Send, known: set[str]
) -> None:
  async for event in subscription:
    if event.intervention_id in known and event.type.startswith(
      'intervention.'
    ):
      continue
    await send(event.envelope())


async def _receive(
  websocket: WebSocket,
  send: Send,
  commands: ModeratorCommandService,
  debate_id: str,
) -> None:
  while True:
    message = await websocket.receive()
    if message['type'] == 'websocket.disconnect':
      return
    command = _parse(message.get('text'))
    if isinstance(command, _Invalid):
      await send(_invalid(debate_id, command))
      continue
    record = await commands.handle(debate_id, command)
    if command.command_id is not None:
      await send(_ack(record))
    elif record.code is not None:
      await send(_error(debate_id, record.code))


@dataclass(frozen=True)
class _Invalid:
  """A message that is not a valid command; `command_id` is kept only
  when it is itself valid, so the sender can match the rejection."""

  command_id: str | None = None
  type: Any = None


def _parse(text: str | None) -> ModeratorCommand | _Invalid:
  if text is None:
    return _Invalid()
  try:
    data = json.loads(text)
  except ValueError:
    return _Invalid()
  if not isinstance(data, dict):
    return _Invalid()
  raw_id = data.get('command_id')
  command_id = (
    raw_id
    if isinstance(raw_id, str) and re.fullmatch(COMMAND_ID_PATTERN, raw_id)
    else None
  )
  if 'command_id' in data and command_id is None:
    return _Invalid()
  if data.get('type') not in COMMAND_TYPES:
    return _Invalid(command_id, data.get('type'))
  try:
    return ModeratorCommand.model_validate(data)
  except ValidationError:
    return _Invalid(command_id, data.get('type'))
