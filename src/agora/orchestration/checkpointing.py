"""SQLite checkpointer factory, kept apart from the application database."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


@asynccontextmanager
async def open_checkpointer(path: Path) -> AsyncIterator[AsyncSqliteSaver]:
  """Yield a ready `AsyncSqliteSaver` backed by the file at `path`."""
  path.parent.mkdir(parents=True, exist_ok=True)
  async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
    await saver.setup()
    yield saver
