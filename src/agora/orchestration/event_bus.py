"""In-process publish/subscribe bus for debate events.

`publish` never awaits: it assigns the next per-debate `seq` and offers the
event to every subscriber without suspending, so a publisher can update
related in-memory state and publish atomically with respect to other
tasks. Each subscriber has a bounded queue; a subscriber that falls behind
until its queue overflows is dropped (its iteration ends and `dropped` is
set) instead of slowing the debate down. It can reconnect and rebuild its
view from a snapshot.

Sequence numbers live in memory and restart after a process restart.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from agora.orchestration.events import DebateEvent, EventType

DEFAULT_QUEUE_SIZE = 1000


class Subscription:
  """Async iterator over the events of one debate, in `seq` order."""

  def __init__(self, debate_id: str, max_queue: int) -> None:
    self.debate_id = debate_id
    self.dropped = False
    self._queue: asyncio.Queue[DebateEvent | None] = asyncio.Queue(max_queue)
    self._closed = False

  def __aiter__(self) -> 'Subscription':
    return self

  async def __anext__(self) -> DebateEvent:
    if self._closed and self._queue.empty():
      raise StopAsyncIteration
    event = await self._queue.get()
    if event is None:
      raise StopAsyncIteration
    return event

  def _offer(self, event: DebateEvent) -> bool:
    """Queue `event`; on overflow drop the subscriber and return False."""
    try:
      self._queue.put_nowait(event)
    except asyncio.QueueFull:
      self.dropped = True
      self._close()
      return False
    return True

  def _close(self) -> None:
    if self._closed:
      return
    self._closed = True
    if self.dropped:
      # Pending events are useless once the subscriber is out of sync.
      while not self._queue.empty():
        self._queue.get_nowait()
    # A full queue already ends iteration once drained by the reader.
    with contextlib.suppress(asyncio.QueueFull):
      self._queue.put_nowait(None)


class EventBus:
  """`EventSink` implementation fanning events out to subscribers."""

  def __init__(self, *, max_queue: int = DEFAULT_QUEUE_SIZE) -> None:
    self._max_queue = max_queue
    self._seq: dict[str, int] = {}
    self._subscribers: dict[str, set[Subscription]] = {}

  def last_seq(self, debate_id: str) -> int:
    """The `seq` of the latest event of the debate, 0 when none."""
    return self._seq.get(debate_id, 0)

  async def publish(
    self,
    type: EventType,
    debate_id: str,
    payload: dict[str, Any],
    *,
    intervention_id: str | None = None,
  ) -> DebateEvent:
    seq = self._seq.get(debate_id, 0) + 1
    self._seq[debate_id] = seq
    event = DebateEvent(
      type=type,
      debate_id=debate_id,
      intervention_id=intervention_id,
      seq=seq,
      payload=payload,
    )
    subscribers = self._subscribers.get(debate_id, set())
    for subscription in list(subscribers):
      if not subscription._offer(event):
        subscribers.discard(subscription)
    return event

  @asynccontextmanager
  async def subscribe(self, debate_id: str) -> AsyncIterator[Subscription]:
    """Register a subscriber for events published after entering.

    Registration happens before the body runs, without suspending, so a
    caller can read related state right after entering and know that any
    later change arrives as an event.
    """
    subscription = Subscription(debate_id, self._max_queue)
    self._subscribers.setdefault(debate_id, set()).add(subscription)
    try:
      yield subscription
    finally:
      subscribers = self._subscribers.get(debate_id)
      if subscribers is not None:
        subscribers.discard(subscription)
        if not subscribers:
          del self._subscribers[debate_id]
      subscription._close()
