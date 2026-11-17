import asyncio

from agora.orchestration.event_bus import EventBus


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
