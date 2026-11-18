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
"""

import contextlib
import sqlite3
from collections.abc import AsyncIterator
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
  await conn.execute('BEGIN IMMEDIATE')
  try:
    yield
  except BaseException:
    # A connection that is gone (`ValueError` from aiosqlite) rolled
    # back on its own: keep the original error, so a cancellation stays
    # a cancellation.
    with contextlib.suppress(sqlite3.Error, ValueError):
      await conn.rollback()
    raise
  await conn.commit()


class SqliteUnitOfWork:
  """The `UnitOfWork` port over one connection."""

  def __init__(self, conn: aiosqlite.Connection) -> None:
    self._conn = conn

  def transaction(self) -> AbstractAsyncContextManager[None]:
    return transaction(self._conn)
