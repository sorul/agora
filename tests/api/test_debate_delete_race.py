"""Deleting a debate while other work races it: a command recorded after
the delete committed, and a DELETE cancelled during the checkpoint
cleanup."""

import asyncio
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from agora.api.routes.debates import DELETABLE_STATUSES
from agora.debate.commands import (
  CommandRecord,
  ModeratorCommand,
  PendingCommand,
)
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from tests.api.helpers import create_debate


def test_a_command_recorded_after_a_delete_is_rejected_cleanly(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  debate_id = create_debate(client)
  original = SqliteModeratorCommandRepository.insert_pending

  async def deleted_first(self: Any, command: PendingCommand) -> None:
    # The DELETE commits between the command's read and its record.
    await self._conn.execute('DELETE FROM debates WHERE id = ?', (debate_id,))
    await self._conn.commit()
    await original(self, command)

  monkeypatch.setattr(
    SqliteModeratorCommandRepository, 'insert_pending', deleted_first
  )

  app = cast(Any, client.app)
  start = ModeratorCommand(type='start', command_id='s1')
  portal = client.portal
  assert portal is not None

  async def handle() -> CommandRecord:
    return await asyncio.wait_for(
      app.state.commands.handle(debate_id, start), timeout=10
    )

  record = portal.call(handle)

  assert record.status == 'rejected'
  assert record.code == 'debate_not_found'
  runner = cast(Any, client.app).state.runner
  assert not runner.is_running(debate_id)


def test_a_delete_cancelled_during_the_cleanup_retries_the_checkpoint(
  client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
  debate_id = create_debate(client)
  app = cast(Any, client.app)
  runner = app.state.runner
  checkpointer = runner._checkpointer
  entered = asyncio.Event()
  real_delete = checkpointer.adelete_thread

  async def hanging(_: str) -> None:
    entered.set()
    await asyncio.Event().wait()

  async def delete_then_cancel() -> None:
    debates = SqliteDebateRepository(app.state.database)
    with monkeypatch.context() as patch:
      patch.setattr(checkpointer, 'adelete_thread', hanging)
      task = asyncio.create_task(
        runner.delete(
          debate_id,
          lambda: debates.delete(debate_id, statuses=DELETABLE_STATUSES),
        )
      )
      await asyncio.wait_for(entered.wait(), timeout=10)
      # The client disconnects: the rows are already gone.
      task.cancel()
      with pytest.raises(asyncio.CancelledError):
        await task

  portal = client.portal
  assert portal is not None
  portal.call(delete_then_cancel)

  assert client.get(f'/api/debates/{debate_id}').status_code == 404
  assert debate_id in runner._orphan_threads
  # The next deletion retries the checkpoint left behind.
  forgotten: list[str] = []

  async def recording(thread_id: str) -> None:
    forgotten.append(thread_id)
    await real_delete(thread_id)

  monkeypatch.setattr(checkpointer, 'adelete_thread', recording)
  other = create_debate(client)
  response = client.delete(f'/api/debates/{other}', params={'confirm': 'true'})
  assert response.status_code == 204
  assert debate_id in forgotten
  assert debate_id not in runner._orphan_threads
