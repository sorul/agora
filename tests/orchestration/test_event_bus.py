import asyncio

from agora.orchestration.event_bus import EventBus, InMemoryEventSequenceStore


async def test_events_get_a_per_debate_monotonic_seq() -> None:
  bus = EventBus()

  first = await bus.publish('round.started', 'a', {'round_number': 1})
  second = await bus.publish('round.started', 'a', {'round_number': 2})
  other = await bus.publish('round.started', 'b', {'round_number': 1})

  assert (first.seq, second.seq, other.seq) == (1, 2, 1)
  assert bus.last_seq('a') == 2
  assert bus.last_seq('missing') == 0
  assert second.envelope() == {
    'type': 'round.started',
    'debate_id': 'a',
    'intervention_id': None,
    'seq': 2,
    'payload': {'round_number': 2},
  }


async def test_subscribers_receive_only_their_debate_after_subscribing() -> (
  None
):
  bus = EventBus()
  await bus.publish('round.started', 'a', {})

  async with bus.subscribe('a') as subscription:
    await bus.publish('intervention.token', 'b', {'text': 'x'})
    await bus.publish('intervention.token', 'a', {'text': 'y'})
    event = await asyncio.wait_for(anext(subscription), 1)

  assert event.seq == 2
  assert event.payload == {'text': 'y'}


async def test_a_slow_subscriber_is_dropped_without_blocking() -> None:
  bus = EventBus(max_queue=2)

  async with bus.subscribe('a') as slow, bus.subscribe('a') as fast:
    received = []
    for index in range(2):
      await bus.publish('intervention.token', 'a', {'text': str(index)})
      received.append(await anext(fast))
    await bus.publish('intervention.token', 'a', {'text': '2'})
    received.append(await anext(fast))
    await bus.publish('intervention.token', 'a', {'text': '3'})

    assert slow.dropped is True
    assert [e async for e in slow] == []
    assert fast.dropped is False
    assert [e.payload['text'] for e in received] == ['0', '1', '2']


async def test_iteration_ends_when_the_subscription_closes() -> None:
  bus = EventBus()
  async with bus.subscribe('a') as subscription:
    await bus.publish('round.started', 'a', {})
  assert [e.seq async for e in subscription] == [1]


class CountingStore(InMemoryEventSequenceStore):
  """Shared across buses to simulate a process restart."""

  def __init__(self, *, suspend: bool = False) -> None:
    super().__init__()
    self.reservations = 0
    self.suspend = suspend

  async def reserve(self, debate_id: str, count: int) -> int:
    self.reservations += 1
    if self.suspend:
      await asyncio.sleep(0)
    return await super().reserve(debate_id, count)


async def test_seq_keeps_growing_after_a_restart() -> None:
  store = CountingStore()
  before = EventBus(sequence_store=store, block_size=4)
  seqs = [(await before.publish('round.started', 'a', {})).seq for _ in '12345']

  after = EventBus(sequence_store=store, block_size=4)
  await after.prepare('a')
  cursor = after.last_seq('a')
  later = [(await after.publish('round.started', 'a', {})).seq for _ in '12']

  assert seqs == [1, 2, 3, 4, 5]
  # Blocks of 4 were reserved: (0, 4] and (4, 8]; the restart skips the
  # unused remainder of the last block.
  assert cursor == 8 >= max(seqs)
  assert later == [9, 10]
  assert store.reservations == 3


async def test_reserves_blocks_not_one_write_per_event() -> None:
  store = CountingStore()
  bus = EventBus(sequence_store=store, block_size=256)

  for _ in range(600):
    await bus.publish('intervention.token', 'a', {'text': 'x'})

  assert bus.last_seq('a') == 600
  assert store.reservations == 3


async def test_concurrent_debates_have_independent_sequences() -> None:
  store = CountingStore(suspend=True)
  bus = EventBus(sequence_store=store, block_size=3)

  async def emit(debate_id: str) -> list[int]:
    return [
      (await bus.publish('intervention.token', debate_id, {})).seq
      for _ in range(10)
    ]

  first, second = await asyncio.gather(emit('a'), emit('b'))

  assert first == second == list(range(1, 11))


async def test_concurrent_publishers_of_one_debate_stay_ordered() -> None:
  bus = EventBus(sequence_store=CountingStore(suspend=True), block_size=2)

  async with bus.subscribe('a') as subscription:
    await asyncio.gather(
      *(bus.publish('intervention.token', 'a', {'n': n}) for n in range(9))
    )
    received = [await anext(subscription) for _ in range(9)]

  assert [e.seq for e in received] == list(range(1, 10))
