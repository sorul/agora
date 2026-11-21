import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from agora.billing.models import CostRecord, TokenUsage
from agora.config import Settings
from agora.debate.models import (
  Debate,
  DebateConfig,
  DebateStatus,
  Intervention,
  InterventionKind,
  RoundStatus,
)
from agora.llm.ports import LLMRequest, LLMResponse, StreamEvent, TextDelta
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.event_bus import EventBus
from agora.orchestration.recovery import (
  INTERRUPTED_MESSAGE,
  PAUSED_MESSAGE,
  reconcile_interrupted_debates,
)
from agora.orchestration.runner import DebateNotStartableError, DebateRunner
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.personas.seed import load_personas, seed_personas
from agora.verification.models import (
  RoundVerification,
  RoundVerificationStatus,
)

PARTY_IDS = tuple(p.party.id for p in load_personas())


class HangingLLM:
  """Streams a few words of every answer, then hangs: a crash stand-in."""

  def __init__(self, words_before_hang: int) -> None:
    self.words_before_hang = words_before_hang
    self.calls = 0

  async def complete(self, request: LLMRequest) -> LLMResponse:
    raise NotImplementedError

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    self.calls += 1
    for n in range(self.words_before_hang):
      yield TextDelta(text=f'palabra{n} ')
    await asyncio.Event().wait()


@pytest.fixture
async def settings(tmp_path: Path) -> AsyncIterator[Settings]:
  settings = Settings(_env_file=None, data_dir=tmp_path)
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  await conn.close()
  yield settings


async def add_debate(
  conn: aiosqlite.Connection, debate_id: str, status: DebateStatus
) -> None:
  debates = SqliteDebateRepository(conn)
  await debates.add(
    Debate(
      id=debate_id,
      topic='Tema',
      party_ids=PARTY_IDS[:2],
      # Sequential openings: these scenarios cut one streaming turn.
      config=DebateConfig(
        rounds=1, max_words_per_intervention=20, parallel_openings=False
      ),
      # Seeded directly: a crash may leave any status behind.
      status=status,
      status_reason=None if status is DebateStatus.CREATED else 'razón',
    )
  )


async def reconcile(settings: Settings, bus: EventBus) -> list[Any]:
  """What a fresh process does at startup, on new connections."""
  conn = await open_database(settings.database_path)
  try:
    async with open_checkpointer(settings.checkpoints_path) as saver:
      return await reconcile_interrupted_debates(
        SqliteRecoveryRepository(conn), saver, bus
      )
  finally:
    await conn.close()


async def test_a_debate_abandoned_mid_stream_is_interrupted(
  settings: Settings,
) -> None:
  # Process 1: a debate is streaming its second intervention when the
  # process "dies": its task is simply never resumed (no cleanup runs).
  first_bus = EventBus()
  llm = HangingLLM(words_before_hang=3)
  async with open_checkpointer(settings.checkpoints_path) as saver:
    conn = await open_database(settings.database_path)
    await add_debate(conn, 'd1', DebateStatus.CREATED)
    await conn.close()
    runner = DebateRunner(
      settings=settings, inner_llm=llm, sink=first_bus, checkpointer=saver
    )
    async with first_bus.subscribe('d1') as subscription:
      await runner.start('d1')
      tokens = 0
      async for event in subscription:
        tokens += event.type == 'intervention.token'
        if tokens == 3:
          break

    # Process 2 starts on the same files while process 1 is "dead".
    second_bus = EventBus()
    recovered = await reconcile(settings, second_bus)

    conn = await open_database(settings.database_path)
    try:
      debate = await SqliteDebateRepository(conn).get('d1')
      rounds = await SqliteRoundRepository(conn).list_rounds('d1')
      costs = await SqliteCostRepository(conn).list_for_debate('d1')
      interventions = await SqliteDebateRepository(conn).list_interventions(
        'd1'
      )
    finally:
      await conn.close()

    # Clean up process 1 without letting it record any outcome.
    runner._settle = _noop  # type: ignore[method-assign]
    await runner.stop('d1')

  assert [r.debate_id for r in recovered] == ['d1']
  assert debate is not None
  assert debate.status is DebateStatus.INTERRUPTED
  assert debate.status_reason == 'server_crash'
  assert [r.status for r in rounds] == [RoundStatus.CANCELLED]
  assert rounds[0].ended_at is not None
  assert interventions == []
  [cost] = costs
  assert cost.accounting_status == 'incomplete'
  assert cost.estimated is True
  assert recovered[0].checkpoint_next_sequence == 1
  assert recovered[0].persisted_interventions == 0


async def _noop(*args: Any, **kwargs: Any) -> None:
  return None


async def test_reconciliation_is_idempotent_and_only_touches_running(
  settings: Settings,
) -> None:
  conn = await open_database(settings.database_path)
  try:
    statuses = {
      'running': DebateStatus.RUNNING,
      'finished': DebateStatus.FINISHED,
      'paused': DebateStatus.PAUSED,
      'created': DebateStatus.CREATED,
    }
    for debate_id, status in statuses.items():
      await add_debate(conn, debate_id, status)
      await SqliteRoundRepository(conn).start_round(debate_id, 1)
      await SqliteCostRepository(conn).save(pending_cost(debate_id))
    await SqliteDebateRepository(conn).append_intervention(
      Intervention(
        id='i1',
        debate_id='running',
        round_number=1,
        sequence=1,
        speaker_id=PARTY_IDS[0],
        kind=InterventionKind.OPENING,
        content='Hola',
      )
    )
  finally:
    await conn.close()

  bus = EventBus()
  async with bus.subscribe('running') as subscription:
    first = await reconcile(settings, bus)
    second = await reconcile(settings, bus)
    event = await asyncio.wait_for(anext(subscription), 1)

  assert [r.debate_id for r in first] == ['running']
  assert second == []
  # No checkpoint exists although an intervention was persisted.
  assert first[0].reason == 'server_crash:checkpoint_mismatch'
  assert event.payload == {
    'status': 'interrupted',
    'reason': 'server_crash:checkpoint_mismatch',
    'message': INTERRUPTED_MESSAGE,
  }
  assert 'servidor' in INTERRUPTED_MESSAGE

  conn = await open_database(settings.database_path)
  try:
    debates = SqliteDebateRepository(conn)
    rounds = SqliteRoundRepository(conn)
    costs = SqliteCostRepository(conn)
    for debate_id, status in statuses.items():
      debate = await debates.get(debate_id)
      assert debate is not None
      [round_] = await rounds.list_rounds(debate_id)
      [cost] = await costs.list_for_debate(debate_id)
      if debate_id == 'running':
        assert debate.status is DebateStatus.INTERRUPTED
        assert round_.status is RoundStatus.CANCELLED
        assert cost.accounting_status == 'incomplete'
        assert cost.cost_eur == Decimal('0.01')
        assert len(await debates.list_interventions(debate_id)) == 1
      else:
        assert debate.status is status
        assert round_.status is RoundStatus.RUNNING
        assert cost.accounting_status == 'pending'
  finally:
    await conn.close()


def pending_cost(debate_id: str) -> CostRecord:
  return CostRecord(
    debate_id=debate_id,
    agent_id=PARTY_IDS[0],
    round_number=1,
    model='fake/debate',
    usage=TokenUsage(prompt_tokens=10, completion_tokens=20),
    cost_eur=Decimal('0.01'),
    purpose='intervention',
    pricing_source='settings',
    accounting_status='pending',
  )


async def test_an_interrupted_debate_cannot_be_started(
  settings: Settings,
) -> None:
  conn = await open_database(settings.database_path)
  await add_debate(conn, 'd1', DebateStatus.RUNNING)
  await conn.close()
  await reconcile(settings, EventBus())

  async with open_checkpointer(settings.checkpoints_path) as saver:
    runner = DebateRunner(
      settings=settings,
      inner_llm=HangingLLM(0),
      sink=EventBus(),
      checkpointer=saver,
    )
    with pytest.raises(DebateNotStartableError) as caught:
      await runner.start('d1')

  assert caught.value.status is DebateStatus.INTERRUPTED


async def test_pending_round_verifications_fail_as_interrupted(
  settings: Settings,
) -> None:
  conn = await open_database(settings.database_path)
  try:
    repo = SqliteVerificationRepository(conn)
    for debate_id, status in (
      ('running', DebateStatus.RUNNING),
      ('paused', DebateStatus.PAUSED),
    ):
      await add_debate(conn, debate_id, status)
      await repo.upsert_round(
        RoundVerification(debate_id=debate_id, round_number=2)
      )
    await repo.upsert_round(
      RoundVerification(
        debate_id='running',
        round_number=1,
        status=RoundVerificationStatus.COMPLETED,
        claim_count=0,
      )
    )
  finally:
    await conn.close()

  await reconcile(settings, EventBus())
  await reconcile(settings, EventBus())

  conn = await open_database(settings.database_path)
  try:
    repo = SqliteVerificationRepository(conn)
    running = await repo.list_rounds('running')
    paused = await repo.list_rounds('paused')
  finally:
    await conn.close()
  assert [(r.round_number, r.status, r.error) for r in running] == [
    (1, RoundVerificationStatus.COMPLETED, None),
    (2, RoundVerificationStatus.FAILED, 'interrupted'),
  ]
  assert running[1].completed_at is not None
  # Only debates left running by the crash are reconciled.
  assert [r.status for r in paused] == [RoundVerificationStatus.PENDING]


@pytest.mark.parametrize(
  ('reason', 'expected'),
  [('moderator_pause', 'moderator_pause'), (None, 'moderator_pause')],
)
async def test_a_pausing_debate_becomes_paused_and_is_never_resumed(
  settings: Settings, reason: str | None, expected: str
) -> None:
  conn = await open_database(settings.database_path)
  try:
    await SqliteDebateRepository(conn).add(
      Debate(
        id='d1',
        topic='Tema',
        party_ids=PARTY_IDS[:2],
        config=DebateConfig(rounds=1, max_words_per_intervention=20),
        status=DebateStatus.PAUSING,
        status_reason=reason,
      )
    )
    await SqliteRoundRepository(conn).start_round('d1', 1)
    await SqliteCostRepository(conn).save(pending_cost('d1'))
  finally:
    await conn.close()

  bus = EventBus()
  async with bus.subscribe('d1') as subscription:
    recovered = await reconcile(settings, bus)
    again = await reconcile(settings, bus)
    event = await asyncio.wait_for(anext(subscription), 1)

  conn = await open_database(settings.database_path)
  try:
    debate = await SqliteDebateRepository(conn).get('d1')
    [cost] = await SqliteCostRepository(conn).list_for_debate('d1')
  finally:
    await conn.close()

  assert [r.debate_id for r in recovered] == ['d1']
  assert recovered[0].reason == expected
  assert again == []
  assert debate is not None
  assert debate.status is DebateStatus.PAUSED
  assert debate.status_reason == expected
  # The cut-off call may have been billed: never under-count it.
  assert cost.accounting_status == 'incomplete'
  assert event.payload == {
    'status': 'paused',
    'reason': expected,
    'message': PAUSED_MESSAGE,
  }


async def test_moderator_rows_unknown_to_the_checkpoint_are_no_mismatch(
  settings: Settings,
) -> None:
  conn = await open_database(settings.database_path)
  try:
    await add_debate(conn, 'd1', DebateStatus.RUNNING)
    await SqliteRoundRepository(conn).start_round('d1', 1)
    # A message persisted between turns, before any checkpoint.
    await SqliteDebateRepository(conn).append_intervention(
      Intervention(
        id='m1',
        debate_id='d1',
        round_number=1,
        sequence=1,
        speaker_id='moderator',
        kind=InterventionKind.MODERATOR,
        content='¿Y el coste?',
      )
    )
  finally:
    await conn.close()

  [recovered] = await reconcile(settings, EventBus())

  assert recovered.reason == 'server_crash'
  assert recovered.persisted_interventions == 1
