"""In-process publish/subscribe bus for debate events.

Sequence numbers are per debate, strictly increasing and durable across
restarts: the bus hands them out from blocks reserved in an
`EventSequenceStore` (hi/lo). A fresh process starts above the persisted
high water, so a client never mistakes a new event for one it already
saw. Without a store (tests), an in-memory one is used.

Emission is atomic: assigning the `seq` and offering the event to every
subscriber happen without suspending, so subscribers see events in `seq`
order. `publish` suspends *before* emitting only when it must load the
debate's high water or reserve a new block (once every `block_size`
events). Publishers that mirror related in-memory state (such as the
live intervention text) therefore update it right after `publish`
returns, never before: emission plus the update then form one atomic
step relative to readers like the WebSocket snapshot.

Each subscriber has a bounded queue; a subscriber that falls behind until
its queue overflows is dropped (its iteration ends and `dropped` is set)
instead of slowing the debate down. It can reconnect and rebuild its view
from a snapshot.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from agora.orchestration.events import (
  DebateEvent,
  EventSequenceStore,
  EventType,
)

DEFAULT_QUEUE_SIZE = 1000
DEFAULT_BLOCK_SIZE = 256


class InMemoryEventSequenceStore:
  """Non-durable `EventSequenceStore`; it never suspends."""

  def __init__(self) -> None:
    self._high_water: dict[str, int] = {}

  async def high_water(self, debate_id: str) -> int:
    return self._high_water.get(debate_id, 0)

  async def reserve(self, debate_id: str, count: int) -> int:
    value = self._high_water.get(debate_id, 0) + count
    self._high_water[debate_id] = value
    return value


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

  def __init__(
    self,
    *,
    max_queue: int = DEFAULT_QUEUE_SIZE,
    sequence_store: EventSequenceStore | None = None,
    block_size: int = DEFAULT_BLOCK_SIZE,
  ) -> None:
    if block_size < 1:
      raise ValueError('block_size must be at least 1')
    self._max_queue = max_queue
    self._store = sequence_store or InMemoryEventSequenceStore()
    self._block_size = block_size
    # Per loaded debate: last `seq` handed out and end of reserved block.
    self._last: dict[str, int] = {}
    self._limit: dict[str, int] = {}
    self._locks: dict[str, asyncio.Lock] = {}
    self._subscribers: dict[str, set[Subscription]] = {}

  def last_seq(self, debate_id: str) -> int:
    """The latest `seq` handed out for the debate, 0 when none.

    After a restart, once `prepare` ran, it is the persisted high water,
    which is at least every `seq` emitted before the restart.
    """
    return self._last.get(debate_id, 0)

  async def prepare(self, debate_id: str) -> None:
    """Load the debate's persisted high water, so `last_seq` is valid."""
    if debate_id in self._last:
      return
    async with self._lock(debate_id):
      await self._load(debate_id)

  async def publish(
    self,
    type: EventType,
    debate_id: str,
    payload: dict[str, Any],
    *,
    intervention_id: str | None = None,
  ) -> DebateEvent:
    seq = self._take(debate_id)
    if seq is None:
      seq = await self._allocate(debate_id)
    # From here on nothing suspends: assignment and fan-out are atomic.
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

  def _take(self, debate_id: str) -> int | None:
    """Hand out the next reserved `seq`, or None if a reservation is due."""
    last = self._last.get(debate_id)
    if last is None or last >= self._limit[debate_id]:
      return None
    self._last[debate_id] = last + 1
    return last + 1

  async def _allocate(self, debate_id: str) -> int:
    async with self._lock(debate_id):
      await self._load(debate_id)
      seq = self._take(debate_id)
      while seq is None:
        limit = await self._store.reserve(debate_id, self._block_size)
        # Never hand out a value below the start of the reserved block.
        self._last[debate_id] = max(
          self._last[debate_id], limit - self._block_size
        )
        self._limit[debate_id] = limit
        seq = self._take(debate_id)
      return seq

  async def _load(self, debate_id: str) -> None:
    if debate_id in self._last:
      return
    high_water = await self._store.high_water(debate_id)
    self._last[debate_id] = high_water
    self._limit[debate_id] = high_water

  def _lock(self, debate_id: str) -> asyncio.Lock:
    return self._locks.setdefault(debate_id, asyncio.Lock())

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
