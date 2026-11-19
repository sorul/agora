"""A party turn and the corrections it makes are persisted in one
transaction, and announced only after it commits. Faults are injected at
the SQL statements and at the event sink, over the real local stack
(FakeLLM, Qdrant local mode and SQLite under `tmp_path`)."""

import asyncio
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import aiosqlite
import pytest

from agora.debate.models import DebateStatus, Intervention
from agora.orchestration.recovery import reconcile_interrupted_debates
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import ClaimResolution, VerifiedClaim
from tests.orchestration import test_persistent_feedback as feedback
from tests.orchestration.test_documentary_debate import Env
from tests.orchestration.test_persistent_feedback import (
  _OWN_LINE,
  RECTIFICATION,
  ScriptedLLM,
)

env = feedback.env

INSERT_INTERVENTION = 'INSERT INTO interventions'
INSERT_CORRECTION = 'INSERT INTO intervention_corrections'


class InjectedFault(Exception):
  """The fault a test injects into one SQL statement."""


def rectify(prompt: str) -> str:
  refs = _OWN_LINE.findall(prompt)
  return ' '.join(f'[RECTIFICO {ref}] {RECTIFICATION}' for ref in refs)


def rectifying_llm() -> ScriptedLLM:
  return ScriptedLLM(contradict={1}, mark=rectify)


class SqlFault:
  """Replaces the first statement of the run that starts with `prefix`
  and matches `when(parameters)` by a raise (or, with `hang`, by a wait
  that never ends)."""

  def __init__(self, prefix: str, *, hang: bool = False) -> None:
    self.prefix = prefix
    self.hang = hang
    self.when: Callable[[Any], bool] = lambda parameters: True
    self.hit = asyncio.Event()
    self.parameters: Any = None
    self.conn: aiosqlite.Connection | None = None

  def matches(self, sql: str, parameters: Any) -> bool:
    return (
      not self.hit.is_set()
      and sql.lstrip().startswith(self.prefix)
      and self.when(parameters)
    )

  def trip(self, conn: aiosqlite.Connection, parameters: Any) -> Awaitable[Any]:
    self.hit.set()
    self.parameters = parameters
    self.conn = conn
    if not self.hang:
      raise InjectedFault(self.prefix)
    return asyncio.Event().wait()


@pytest.fixture
def faults(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[SqlFault]]:
  installed: list[SqlFault] = []
  original = aiosqlite.Connection.execute

  def execute(
    self: aiosqlite.Connection, sql: str, parameters: Any = None
  ) -> Any:
    for fault in installed:
      if fault.matches(sql, parameters):
        return fault.trip(self, parameters)
    return original(self, sql, parameters)

  monkeypatch.setattr(aiosqlite.Connection, 'execute', execute)
  yield installed


class HeldCommit:
  """Holds the connection's worker thread right before the commit of
  the first transaction that wrote a correction row, so the commit stays
  queued (aiosqlite runs it anyway once released)."""

  def __init__(self) -> None:
    self.gate = threading.Event()
    self.hit = asyncio.Event()
    self.corrected = False
    self.held: asyncio.Future[Any] | None = None

  async def release(self) -> None:
    self.gate.set()
    if self.held is not None:
      await self.held


@pytest.fixture
async def held_commit(
  monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[HeldCommit]:
  held = HeldCommit()
  execute = aiosqlite.Connection.execute
  commit = aiosqlite.Connection.commit

  def watching(
    self: aiosqlite.Connection, sql: str, parameters: Any = None
  ) -> Any:
    if sql.lstrip().startswith(INSERT_CORRECTION):
      held.corrected = True
    return execute(self, sql, parameters)

  async def holding(self: aiosqlite.Connection) -> None:
    if held.corrected and held.held is None:
      await self.create_function('agora_hold', 0, lambda: held.gate.wait(30))
      held.held = asyncio.ensure_future(execute(self, 'SELECT agora_hold()'))
      await asyncio.sleep(0)
      # Set right before the commit is queued (synchronously, on await).
      held.hit.set()
    await commit(self)

  monkeypatch.setattr(aiosqlite.Connection, 'execute', watching)
  monkeypatch.setattr(aiosqlite.Connection, 'commit', holding)
  yield held
  await held.release()


async def stored(env: Env) -> list[Intervention]:
  return await SqliteDebateRepository(env.conn).list_interventions('d1')


async def round_one_claims(env: Env) -> list[VerifiedClaim]:
  repo = SqliteVerificationRepository(env.conn)
  claims = await repo.list_claims('d1', round_number=1)
  found = [c for c in claims if c.contradicted]
  assert found
  return found


async def status(env: Env) -> DebateStatus:
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  return debate.status


async def assert_nothing_of(env: Env, intervention_id: str) -> None:
  """The turn left no row behind and nothing was announced for it."""
  assert intervention_id not in {i.id for i in await stored(env)}
  repo = SqliteVerificationRepository(env.conn)
  assert await repo.list_corrections('d1') == []
  for claim in await round_one_claims(env):
    assert claim.resolution is ClaimResolution.OPEN
  announced = {
    e.intervention_id for e in env.bus.of_type('intervention.completed')
  }
  assert intervention_id not in announced
  assert env.bus.of_type('claim.resolved') == []
  assert env.bus.of_type('correction.recorded') == []


async def assert_corrected_once(env: Env) -> None:
  """Every rectified claim has exactly one correction row, written by a
  persisted intervention of the same speaker."""
  repo = SqliteVerificationRepository(env.conn)
  rows = await repo.list_corrections('d1')
  by_id = {i.id: i for i in await stored(env)}
  claims = await round_one_claims(env)
  assert sorted(r.claim_id for r in rows) == sorted(c.claim.id for c in claims)
  for claim in claims:
    assert claim.resolution is ClaimResolution.CORRECTED
    author = by_id[claim.resolved_by_intervention_id or '']
    assert author.speaker_id == claim.claim.speaker_id
  for row in rows:
    assert row.intervention_id in by_id


def correcting(parameters: Any) -> bool:
  """An `interventions` insert of a turn that rectifies."""
  return RECTIFICATION in str(parameters[6])


async def test_a_failure_before_the_turn_is_stored_writes_nothing(
  env: Env, faults: list[SqlFault]
) -> None:
  fault = SqlFault(INSERT_INTERVENTION)
  fault.when = correcting
  faults.append(fault)
  await env.create(rounds=2)
  runner = env.runner(rectifying_llm(), env.provider)

  await runner.start('d1')
  await runner.wait('d1')

  assert fault.hit.is_set()
  assert await status(env) is DebateStatus.FAILED
  await assert_nothing_of(env, fault.parameters[0])


async def test_a_failure_between_the_turn_and_its_corrections_writes_nothing(
  env: Env, faults: list[SqlFault]
) -> None:
  fault = SqlFault(INSERT_CORRECTION)
  faults.append(fault)
  await env.create(rounds=2)
  runner = env.runner(rectifying_llm(), env.provider)

  await runner.start('d1')
  await runner.wait('d1')

  assert fault.hit.is_set()
  assert await status(env) is DebateStatus.FAILED
  # `intervention_corrections` (debate, intervention, claim, …).
  await assert_nothing_of(env, fault.parameters[1])


async def test_a_failure_after_the_commit_keeps_turn_and_corrections(
  env: Env,
) -> None:
  await env.create(rounds=2)
  runner = env.runner(rectifying_llm(), env.provider)
  publish = env.bus.publish
  failed: list[str] = []

  async def failing(type: Any, debate_id: str, payload: Any, **kw: Any) -> Any:
    content = str(payload.get('intervention', {}).get('content', ''))
    rectifies = RECTIFICATION in content
    if type == 'intervention.completed' and rectifies and not failed:
      failed.append(payload['intervention']['id'])
      raise InjectedFault('publish')
    return await publish(type, debate_id, payload, **kw)

  env.bus.publish = failing  # type: ignore[method-assign]

  await runner.start('d1')
  await runner.wait('d1')

  assert failed
  assert await status(env) is DebateStatus.FAILED
  [author] = [i for i in await stored(env) if i.id == failed[0]]
  repo = SqliteVerificationRepository(env.conn)
  rows = await repo.list_corrections('d1')
  own = [
    c
    for c in await round_one_claims(env)
    if c.claim.speaker_id == author.speaker_id
  ]
  assert own
  assert sorted(r.claim_id for r in rows if r.intervention_id == author.id) == (
    sorted(c.claim.id for c in own)
  )
  for claim in own:
    assert claim.resolution is ClaimResolution.CORRECTED
    assert claim.resolved_by_intervention_id == author.id
  # Nothing about the corrections was announced before the turn.
  assert env.bus.of_type('claim.resolved') == []


async def test_corrections_are_announced_after_the_turn(env: Env) -> None:
  await env.create(rounds=2)

  await env.run(rectifying_llm(), env.provider)

  await assert_corrected_once(env)
  order = [
    (e.type, e.intervention_id)
    for e in env.bus.events
    if e.type
    in ('intervention.completed', 'claim.resolved', 'correction.recorded')
  ]
  for kind, author in order:
    if kind == 'intervention.completed':
      continue
    assert order.index(('intervention.completed', author)) < order.index(
      (kind, author)
    )
  # Per turn: its resolutions first, then every recorded correction.
  authors = {a for k, a in order if k == 'correction.recorded'}
  assert authors
  for author in authors:
    kinds = [k for k, a in order if a == author]
    resolved = [i for i, k in enumerate(kinds) if k == 'claim.resolved']
    recorded = [i for i, k in enumerate(kinds) if k == 'correction.recorded']
    assert resolved and recorded and max(resolved) < min(recorded)


async def test_a_cancel_inside_the_transaction_keeps_nothing(
  env: Env, faults: list[SqlFault]
) -> None:
  fault = SqlFault(INSERT_CORRECTION, hang=True)
  faults.append(fault)
  await env.create(rounds=2)
  runner = env.runner(rectifying_llm(), env.provider)

  await runner.start('d1')
  await asyncio.wait_for(fault.hit.wait(), 60)
  # `stop` cancels the task right away (a pause first persists
  # `pausing` on another connection, so it waits for the commit).
  assert await runner.stop('d1') is True

  assert await status(env) is DebateStatus.STOPPED
  await assert_nothing_of(env, fault.parameters[1])
  [cancelled] = env.bus.of_type('intervention.cancelled')
  assert cancelled.intervention_id == fault.parameters[1]


async def test_a_cancel_while_committing_announces_the_stored_turn(
  env: Env, held_commit: HeldCommit
) -> None:
  await env.create(rounds=2)
  runner = env.runner(rectifying_llm(), env.provider)

  await runner.start('d1')
  await asyncio.wait_for(held_commit.hit.wait(), 60)
  # The turn's commit is queued; `stop` cancels the run meanwhile.
  stopping = asyncio.create_task(runner.stop('d1'))
  for _ in range(10):
    await asyncio.sleep(0)
  await held_commit.release()
  assert await stopping is True

  assert await status(env) is DebateStatus.STOPPED
  rows = await SqliteVerificationRepository(env.conn).list_corrections('d1')
  assert rows
  [author] = {r.intervention_id for r in rows}
  assert author in {i.id for i in await stored(env)}
  # A stored turn is announced as completed, never as cancelled.
  cancelled = {
    e.intervention_id for e in env.bus.of_type('intervention.cancelled')
  }
  assert author not in cancelled
  completed = [
    e.intervention_id for e in env.bus.of_type('intervention.completed')
  ]
  assert completed.count(author) == 1
  # Its corrections are announced after it, as after a normal commit.
  resolved = {e.intervention_id for e in env.bus.of_type('claim.resolved')}
  recorded = {e.intervention_id for e in env.bus.of_type('correction.recorded')}
  assert author in resolved and author in recorded


async def test_a_crash_inside_the_transaction_recovers_consistently(
  env: Env, faults: list[SqlFault]
) -> None:
  fault = SqlFault(INSERT_CORRECTION, hang=True)
  faults.append(fault)
  await env.create(rounds=2)
  runner = env.runner(rectifying_llm(), env.provider)

  await runner.start('d1')
  await asyncio.wait_for(fault.hit.wait(), 60)
  # The process "dies": its connection goes away without a commit.
  assert fault.conn is not None
  await fault.conn.close()
  recovered = await reconcile_interrupted_debates(
    SqliteRecoveryRepository(env.conn),
    env.runner_args['checkpointer'],
    env.bus,
  )

  assert [r.debate_id for r in recovered] == ['d1']
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.INTERRUPTED
  assert debate.status_reason == 'server_crash'
  await assert_nothing_of(env, fault.parameters[1])

  # Clean up the dead run without letting it record any outcome.
  runner._settle = _noop  # type: ignore[method-assign]
  await runner.stop('d1')

  again = env.runner(rectifying_llm(), env.provider)
  await again.resume('d1')
  await again.wait('d1')

  assert await status(env) is DebateStatus.FINISHED
  await assert_corrected_once(env)


async def _noop(*args: Any, **kwargs: Any) -> None:
  return None
