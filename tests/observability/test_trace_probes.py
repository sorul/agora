"""Regression probes of the Phase 6 trace events (S8): ordering, dedup,
chain resilience, shutdown flush, diagnostic export cleaning and cache
counters."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from agora.analytics.service import debate_analytics
from agora.config import Settings
from agora.debate.commands import ModeratorCommand
from agora.debate.models import Debate, DebateConfig, DebateStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.observability.diagnostic_export import build_diagnostic_export
from agora.observability.trace import TraceEvent, TraceStore
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.event_bus import EventBus
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.analytics_repository import (
  SqliteAnalyticsRepository,
)
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import load_personas, seed_personas

PARTY_IDS = tuple(p.party.id for p in load_personas())[:2]
SECRET_TOPIC = 'TEMA-SECRETO-XYZ'


def _settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None, data_dir=tmp_path, fake_stream_delay_seconds=0.001
  )


async def _seed(settings: Settings) -> None:
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    await SqliteDebateRepository(conn).add(
      Debate(
        id='d1',
        topic=SECRET_TOPIC,
        party_ids=PARTY_IDS,
        config=DebateConfig(max_words_per_intervention=20),
      )
    )
  finally:
    await conn.close()


def cmd(type_: Any, cid: str | None, **payload: Any) -> ModeratorCommand:
  return ModeratorCommand(type=type_, command_id=cid, payload=payload)


async def _stored(tmp_path: Path, kind: str | None = None) -> list[TraceEvent]:
  conn = await open_database(tmp_path / 'agora.db')
  try:
    events = await SqliteTraceRepository(conn).list_for_debate('d1')
  finally:
    await conn.close()
  return [e for e in events if kind is None or e.kind == kind]


OpenTrace = Callable[[], Awaitable[TraceStore]]


async def _with_service(
  tmp_path: Path, open_trace: OpenTrace | None = None
) -> tuple[DebateRunner, ModeratorCommandService, Any]:
  settings = _settings(tmp_path)
  await _seed(settings)
  saver_cm = open_checkpointer(settings.checkpoints_path)
  saver = await saver_cm.__aenter__()
  runner = DebateRunner(
    settings=settings,
    inner_llm=FakeLLM(
      responder=SpanishDebateResponder(), chunk_delay_seconds=0.001
    ),
    sink=EventBus(),
    checkpointer=saver,
    open_trace=open_trace,
  )
  service = ModeratorCommandService(
    runner=runner, connect=lambda: open_database(settings.database_path)
  )
  return runner, service, saver_cm


# S8: one event per settled command, replays add none, order preserved,
# even when commands (and replays) arrive concurrently.
async def test_concurrent_commands_and_replays_trace_once_in_order(
  tmp_path: Path,
) -> None:
  runner, service, saver_cm = await _with_service(tmp_path)
  try:
    await service.handle('d1', cmd('start', 's'))
    await service.handle('d1', cmd('pause', 'p'))
    sent = [cmd('set_budget', f'b{i}', max_cost_eur=1 + i) for i in range(15)]
    # Every id sent twice, all at once.
    records = await asyncio.gather(
      *(service.handle('d1', c) for c in sent + sent)
    )
    await service.handle('d1', cmd('stop', 'x'))
    await service.flush_traces()
    assert not runner._trace_tails
    traced = await _stored(tmp_path, 'moderator_command')
    ids = [e.payload['command_id'] for e in traced]
    assert len(ids) == len(set(ids)) == 15 + 3
    settled = sorted(
      {r.command_id: r for r in records}.values(), key=lambda r: r.settled_at
    )
    budget_ids = [i for i in ids if i.startswith('b')]
    assert budget_ids == [r.command_id for r in settled]
    assert all(SECRET_TOPIC not in json.dumps(e.payload) for e in traced)
  finally:
    await runner.shutdown()
    await saver_cm.__aexit__(None, None, None)


# A failing trace store for the first events must not break the chain.
async def test_chain_survives_failed_writes(tmp_path: Path) -> None:
  calls = {'n': 0}
  settings = _settings(tmp_path)

  async def flaky() -> TraceStore:
    calls['n'] += 1
    if calls['n'] <= 2:
      raise RuntimeError('down')
    return SqliteTraceRepository(await open_database(settings.database_path))

  runner, service, saver_cm = await _with_service(tmp_path, flaky)
  try:
    for i in range(5):
      await service.handle('d1', cmd('retry_verification', f'r{i}'))
    await service.flush_traces()
    ids = [
      e.payload['command_id']
      for e in await _stored(tmp_path, 'moderator_command')
    ]
    assert ids == ['r2', 'r3', 'r4']
  finally:
    await runner.shutdown()
    await saver_cm.__aexit__(None, None, None)


# Shutdown flush waits for writes blocked by another writer, then ends.
async def test_flush_waits_for_a_held_write_lock_then_completes(
  tmp_path: Path,
) -> None:
  runner, _, saver_cm = await _with_service(tmp_path)
  blocker = await aiosqlite.connect(tmp_path / 'agora.db')
  try:
    await blocker.execute('BEGIN IMMEDIATE')
    # Commands write their own rows, so schedule trace events directly.
    for i in range(3):
      runner.trace_later(
        'd1',
        [{'kind': 'moderator_command', 'payload': {'command_id': f'l{i}'}}],
      )

    async def release() -> None:
      await asyncio.sleep(1.0)
      await blocker.rollback()

    started = time.monotonic()
    await asyncio.gather(release(), runner.flush_traces())
    elapsed = time.monotonic() - started
    assert elapsed < 4.5, elapsed
    ids = [e.payload['command_id'] for e in await _stored(tmp_path)]
    assert ids == ['l0', 'l1', 'l2']
  finally:
    await blocker.close()
    await runner.shutdown()
    await saver_cm.__aexit__(None, None, None)


SMUGGLED = 'SMUGGLED-PROMPT-TEXT'


@pytest.mark.parametrize('status', [s.value for s in DebateStatus])
async def test_diagnostic_export_drops_text_for_every_status(
  tmp_path: Path, status: str
) -> None:
  settings = _settings(tmp_path)
  await _seed(settings)
  conn = await open_database(settings.database_path)
  try:
    await conn.execute(
      "UPDATE debates SET status = ? WHERE id = 'd1'", (status,)
    )
    await conn.commit()
    repo = SqliteTraceRepository(conn)
    for payload in (
      {'Prompt': SMUGGLED},
      {'nested': {'items': [{'TEXT': SMUGGLED}, {'reasoning': SMUGGLED}]}},
      {'api_key': SMUGGLED, 'authorization': SMUGGLED},
      {'topic': SECRET_TOPIC},
    ):
      await repo.append(
        TraceEvent(
          debate_id='d1',
          kind='topic_changed',
          ts=datetime.now(UTC),
          payload=payload,
        )
      )
    doc = await build_diagnostic_export(
      conn, 'd1', default_model='fake', generated_at=datetime.now(UTC)
    )
  finally:
    await conn.close()
  dumped = json.dumps(doc, ensure_ascii=False)
  assert SMUGGLED not in dumped
  assert SECRET_TOPIC not in dumped
  assert doc['debate']['status'] == status
  assert len(doc['events']) == 4


# Unknown payload keys (free text such as a claim) never reach the export.
async def test_diagnostic_export_drops_unknown_payload_keys(
  tmp_path: Path,
) -> None:
  settings = _settings(tmp_path)
  await _seed(settings)
  conn = await open_database(settings.database_path)
  try:
    await SqliteTraceRepository(conn).append(
      TraceEvent(
        debate_id='d1',
        kind='verification',
        ts=datetime.now(UTC),
        payload={
          'status': 'completed',
          'claim': SMUGGLED,
          'summary': SMUGGLED,
          'excerpt': SMUGGLED,
          'verdicts': {'supported': 1, 'title': SMUGGLED},
        },
      )
    )
    doc = await build_diagnostic_export(
      conn, 'd1', default_model='fake', generated_at=datetime.now(UTC)
    )
  finally:
    await conn.close()
  assert doc['events'][0]['payload'] == {
    'status': 'completed',
    'verdicts': {'supported': 1},
  }
  assert SMUGGLED not in json.dumps(doc, ensure_ascii=False)


# S8 / analytics: failed retrievals are excluded consistently.
async def test_failed_retrievals_excluded_from_both_counters(
  tmp_path: Path,
) -> None:
  settings = _settings(tmp_path)
  await _seed(settings)
  conn = await open_database(settings.database_path)
  try:
    repo = SqliteTraceRepository(conn)
    for payload in (
      {'cache_hit': True},
      {'cache_hit': False},
      {'cache_hit': False, 'error': 'retrieval_unavailable'},
      {'error': 'not_configured'},
    ):
      await repo.append(
        TraceEvent(
          debate_id='d1',
          kind='retrieval',
          ts=datetime.now(UTC),
          payload=payload,
        )
      )
    counters = await repo.cache_counters('d1')
    analytics = await debate_analytics(SqliteAnalyticsRepository(conn), 'd1')
    doc = await build_diagnostic_export(
      conn, 'd1', default_model='fake', generated_at=datetime.now(UTC)
    )
  finally:
    await conn.close()
  assert (counters.retrieval_searches, counters.retrieval_cache_hits) == (2, 1)
  r = analytics.retrieval
  assert (r.cache_lookups, r.cache_hits, r.cache_hit_rate) == (2, 1, 0.5)
  assert doc['analytics']['retrieval']['cache_lookups'] == 2
