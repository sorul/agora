"""WebSocket `/ws/debates/{id}`: live debate events and moderator controls.

Every server message uses the envelope `{type, debate_id, intervention_id,
seq, payload}`. On connect the server loads the debate's durable `seq`
high water, subscribes to the event bus, then sends one
`debate.snapshot` (persisted state plus the partial text of the
intervention being streamed, if any) whose `seq` is the last event
already reflected in it; live events follow (all with a greater `seq`),
minus intervention events already covered by the snapshot. `seq` keeps
growing across server restarts, so the snapshot cursor after a restart
is greater than or equal to every `seq` sent before it. Replies to this
connection only (errors about client messages) carry `seq: null`.

Client messages are JSON objects whose `type` is `start`, `stop`,
`retry_verification` or `skip_verification`. The last two are the
moderator's decision on an `awaiting_verification` debate (retry the
failed round verification, or continue without it); in any other status
they answer `not_awaiting_verification`. Disconnecting only unsubscribes;
the debate keeps running.
"""

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from typing import Any, cast

from fastapi import APIRouter, WebSocket

from agora.api.queries import load_debate_detail
from agora.debate.errors import DebateNotFoundError
from agora.orchestration.event_bus import EventBus, Subscription
from agora.orchestration.runner import (
  DebateAlreadyRunningError,
  DebateNotAwaitingVerificationError,
  DebateNotStartableError,
  DebateRunner,
)

router = APIRouter()

NOT_FOUND_CLOSE_CODE = 4404
# Standard "try again later": the client fell behind and should reconnect.
DROPPED_CLOSE_CODE = 1013

Send = Callable[[dict[str, Any]], Awaitable[None]]

_ERRORS = {
  'debate_not_found': 'El debate no existe.',
  'invalid_message': (
    'Mensaje no válido: se espera JSON con "type" igual a "start", "stop",'
    ' "retry_verification" o "skip_verification".'
  ),
  'already_running': 'El debate ya está en marcha.',
  'not_startable': 'Solo se puede iniciar un debate recién creado.',
  'not_running': 'El debate no está en marcha.',
  'not_awaiting_verification': (
    'El debate no está esperando una decisión sobre la verificación.'
  ),
}
_COMMANDS = ('start', 'stop', 'retry_verification', 'skip_verification')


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
    'error', debate_id, {'code': code, 'message': _ERRORS[code]}, seq=None
  )


@router.websocket('/ws/debates/{debate_id}')
async def debate_socket(websocket: WebSocket, debate_id: str) -> None:
  state = websocket.app.state
  bus = cast(EventBus, state.event_bus)
  runner = cast(DebateRunner, state.runner)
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
    live = runner.live(debate_id)
    live_payload = (
      None if live is None else {**live.started_payload(), 'text': live.text}
    )
    detail = await load_debate_detail(state.database, debate_id)
    if detail is None:
      await send(_error(debate_id, 'debate_not_found'))
      await websocket.close(code=NOT_FOUND_CLOSE_CODE)
      return
    known = {i.id for i in detail.interventions}
    if live is not None and live.intervention_id in known:
      live_payload = None
    snapshot = detail.model_dump(mode='json')
    snapshot['live_intervention'] = live_payload
    await send(_envelope('debate.snapshot', debate_id, snapshot, seq=seq))

    forward = asyncio.create_task(_forward(subscription, send, known))
    receive = asyncio.create_task(_receive(websocket, send, runner, debate_id))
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
  websocket: WebSocket, send: Send, runner: DebateRunner, debate_id: str
) -> None:
  while True:
    message = await websocket.receive()
    if message['type'] == 'websocket.disconnect':
      return
    command = _parse(message.get('text'))
    if command in ('start', 'retry_verification', 'skip_verification'):
      code = await _launch(runner, debate_id, command)
    elif command == 'stop':
      stopped = await runner.stop(debate_id)
      code = None if stopped else 'not_running'
    else:
      code = 'invalid_message'
    if code is not None:
      await send(_error(debate_id, code))


def _parse(text: str | None) -> str | None:
  if text is None:
    return None
  try:
    data = json.loads(text)
  except ValueError:
    return None
  if not isinstance(data, dict):
    return None
  command = data.get('type')
  return command if command in _COMMANDS else None


async def _launch(
  runner: DebateRunner, debate_id: str, command: str
) -> str | None:
  actions = {
    'start': runner.start,
    'retry_verification': runner.retry_verification,
    'skip_verification': runner.skip_verification,
  }
  try:
    await actions[command](debate_id)
  except DebateAlreadyRunningError:
    return 'already_running'
  except DebateNotStartableError:
    return 'not_startable'
  except DebateNotAwaitingVerificationError:
    return 'not_awaiting_verification'
  except DebateNotFoundError:
    return 'debate_not_found'
  return None
