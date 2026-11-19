"""A short write transaction over one aiosqlite connection.

`transaction(conn)` starts `BEGIN IMMEDIATE` (the write lock is taken on
entry, so the writes inside never fail half-way on a busy database),
commits when the block ends normally and rolls back on any exception,
cancellation included. The caller that opens it owns it: everything
inside uses the no-commit repository writes (`insert_intervention`,
`record_correction`…), never a committing method.

Nesting is refused: entering it on a connection that already has a
transaction open (another `transaction` block, or a pending implicit one
left by a no-commit write) raises `NestedTransactionError`, which also
rolls the outer block back. A silent no-op inner block would hide that
the inner caller does not own the commit.

Keep the block short: only SQL statements, never an LLM call, an
embedding, a network operation or an event publication. Nothing else may
write on the same connection while it is open (a committing write would
commit the block's partial work).

Cancellation: aiosqlite runs every statement it has queued on its worker
thread even when the awaiting task is cancelled. So a cancellation that
arrives while `BEGIN IMMEDIATE` or the commit is pending does not
surface until that statement has finished: after a cancelled BEGIN the
transaction is rolled back, after a cancelled commit its outcome stands
(stored, or rolled back if it failed). Either way the connection is left
without an open transaction and the caller gets the original
`CancelledError` (or error), knowing that the stored state is settled.

Locking: `BEGIN IMMEDIATE` waits up to the busy timeout of the
connection (aiosqlite/sqlite3 default: 5 s) for another connection's
write lock. On timeout it raises `sqlite3.OperationalError: database is
locked` and nothing is written; for a party turn the debate run fails.
The blocks are SQL-only and take milliseconds, so the wait is short in
practice.
"""

import asyncio
import contextlib
import sqlite3
from collections.abc import AsyncIterator, Awaitable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import aiosqlite

__all__ = ['NestedTransactionError', 'SqliteUnitOfWork', 'transaction']


class NestedTransactionError(RuntimeError):
  """A transaction was opened on a connection that already has one."""

  def __init__(self) -> None:
    super().__init__('a transaction is already open on this connection')


@asynccontextmanager
async def transaction(conn: aiosqlite.Connection) -> AsyncIterator[None]:
  """Commit the block's writes together, or none of them."""
  if conn.in_transaction:
    raise NestedTransactionError()
  try:
    await _settled(conn.execute('BEGIN IMMEDIATE'))
    yield
    await _settled(conn.commit())
  except BaseException:
    # A connection that is gone (`ValueError` from aiosqlite) rolled
    # back on its own: keep the original error, so a cancellation stays
    # a cancellation.
    with contextlib.suppress(sqlite3.Error, ValueError):
      if conn.in_transaction:
        await conn.rollback()
    raise


async def _settled(statement: Awaitable[object]) -> None:
  """Await `statement` to its end, even across a cancellation of the
  caller (the worker thread runs it anyway), then re-raise that
  cancellation, chained to the statement's error if it failed."""
  task = asyncio.ensure_future(statement)
  cancelled = False
  while not task.done():
    try:
      await asyncio.shield(task)
    except asyncio.CancelledError:
      if task.cancelled():
        raise
      cancelled = True
    except BaseException:
      break  # The statement's error, re-raised below.
  if cancelled:
    raise asyncio.CancelledError() from task.exception()
  task.result()


class SqliteUnitOfWork:
  """The `UnitOfWork` port over one connection."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  def transaction(self) -> AbstractAsyncContextManager[None]:
    return transaction(self._conn)
