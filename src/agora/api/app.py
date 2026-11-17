"""FastAPI application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from agora.api.routes import health
from agora.config import Settings, get_settings
from agora.persistence.sqlite.database import apply_migrations, open_database


def create_app(settings: Settings | None = None) -> FastAPI:
  """Build the app; the lifespan owns the SQLite connection."""
  resolved = settings or get_settings()
  logging.basicConfig(level=resolved.log_level)

  @asynccontextmanager
  async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    database = await open_database(resolved.database_path)
    try:
      await apply_migrations(database)
      app.state.settings = resolved
      app.state.database = database
      yield
    finally:
      await database.close()

  app = FastAPI(title='Ágora', version='0.1.0', lifespan=lifespan)
  app.include_router(health.router)
  return app
