"""FastAPI dependencies resolving resources stored on `app.state`."""

from typing import cast

import aiosqlite
from fastapi import Request


def get_database(request: Request) -> aiosqlite.Connection:
  return cast(aiosqlite.Connection, request.app.state.database)
