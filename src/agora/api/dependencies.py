"""FastAPI dependencies resolving resources stored on `app.state`.

`database` is one aiosqlite connection shared by request handlers.
aiosqlite runs its operations one at a time, but repositories commit (or
roll back) per method, so two concurrent writes on the same connection
could commit or roll back each other's work. Request handlers only write
when creating a debate, under `database_write_lock`; debates write through
their own connection inside `DebateRunner`.
"""

import asyncio
from typing import cast

import aiosqlite
from fastapi import Request


def get_database(request: Request) -> aiosqlite.Connection:
  return cast(aiosqlite.Connection, request.app.state.database)


def get_write_lock(request: Request) -> asyncio.Lock:
  return cast(asyncio.Lock, request.app.state.database_write_lock)
