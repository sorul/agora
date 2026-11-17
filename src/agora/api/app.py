"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from agora.api.routes import debate_socket, debates, health, parties
from agora.config import Settings, get_settings
from agora.llm.factory import build_inner_llm
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.event_bus import EventBus
from agora.orchestration.recovery import reconcile_interrupted_debates
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.event_sequence_store import (
  SqliteEventSequenceStore,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from agora.personas.seed import seed_fictional_personas


def create_app(settings: Settings | None = None) -> FastAPI:
  """Build the app; the lifespan owns every long-lived resource.

  Startup opens and migrates the database, seeds the fictional personas,
  opens the LangGraph checkpointer and builds the event bus (with durable
  per-debate sequence numbers), reconciles debates an unexpected
  termination left `running` (they become `interrupted`, see
  `orchestration.recovery`) and builds the debate runner. Shutdown stops
  running debates (reason `server_shutdown`) before closing the
  checkpointer and the database.
  """
  resolved = settings or get_settings()
  logging.basicConfig(level=resolved.log_level)

  @asynccontextmanager
  async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
      database = await open_database(resolved.database_path)
      stack.push_async_callback(database.close)
      await apply_migrations(database)
      await seed_fictional_personas(SqlitePersonaRepository(database))
      checkpointer = await stack.enter_async_context(
        open_checkpointer(resolved.checkpoints_path)
      )
      # The sequence store commits on its own connection (see its module).
      sequences = await open_database(resolved.database_path)
      stack.push_async_callback(sequences.close)
      bus = EventBus(sequence_store=SqliteEventSequenceStore(sequences))
      # Before serving: debates a crash left `running` become `interrupted`.
      await reconcile_interrupted_debates(
        SqliteRecoveryRepository(database), checkpointer, bus
      )
      runner = DebateRunner(
        settings=resolved,
        inner_llm=build_inner_llm(resolved),
        sink=bus,
        checkpointer=checkpointer,
      )
      stack.push_async_callback(runner.shutdown)
      app.state.settings = resolved
      app.state.database = database
      app.state.database_write_lock = asyncio.Lock()
      app.state.event_bus = bus
      app.state.runner = runner
      yield

  app = FastAPI(title='Ágora', version='0.1.0', lifespan=lifespan)
  app.include_router(health.router)
  app.include_router(parties.router)
  app.include_router(debates.router)
  app.include_router(debate_socket.router)
  return app
