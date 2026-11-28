"""FastAPI application factory."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from agora.api.routes import (
  analytics,
  debate_socket,
  debates,
  documents,
  exports,
  external_sources,
  health,
  models,
  parties,
)
from agora.api.routes import settings as settings_routes
from agora.config import Settings, get_settings
from agora.knowledge.runtime import KnowledgeRuntime
from agora.llm.factory import build_inner_llm
from agora.observability import configure_logging, shutdown_logging
from agora.observability.trace import TraceRecorder
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.commands import ModeratorCommandService
from agora.orchestration.directed_questions import settle_terminal_questions
from agora.orchestration.event_bus import EventBus
from agora.orchestration.recovery import (
  reconcile_interrupted_debates,
  settle_pending_commands,
)
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)
from agora.persistence.sqlite.event_sequence_store import (
  SqliteEventSequenceStore,
)
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.question_repository import (
  SqliteDirectedQuestionRepository,
)
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from agora.persistence.sqlite.settings_repository import (
  SqliteSettingsRepository,
)
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import seed_personas
from agora.search.service import build_search_provider
from agora.settings_store.service import SettingsStore


def create_app(settings: Settings | None = None) -> FastAPI:
  """Build the app; the lifespan owns every long-lived resource.

  Startup configures structured logging (`agora.observability`), opens
  and migrates the database, applies the stored setting overrides
  (`agora.settings_store`: the environment wins; logging is configured
  again when they change it), seeds the party catalog
  (never deleting stored parties that left it),
  opens the LangGraph checkpointer and builds the event bus (with durable
  per-debate sequence numbers), reconciles debates an unexpected
  termination left `running` (they become `interrupted`, see
  `orchestration.recovery`), builds the debate runner and creates the
  knowledge runtime without initializing it (the embedding model loads on
  first document use, see `knowledge.runtime`). Shutdown lets in-flight
  moderator commands settle (bounded, see
  `ModeratorCommandService.shutdown`), stops running
  debates (reason `server_shutdown`), closes the knowledge runtime (which
  releases the Qdrant directory lock), then the checkpointer and the
  database, and finally drains and closes the logs.
  """
  base = settings or get_settings()

  @asynccontextmanager
  async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as stack:
      # First in, last out: every other resource logs its shutdown before
      # the log queue is drained and the files are closed.
      configure_logging(base)
      stack.callback(shutdown_logging)
      database = await open_database(base.database_path)
      stack.push_async_callback(database.close)
      await apply_migrations(database)
      store = await SettingsStore.load(base, SqliteSettingsRepository(database))
      resolved = store.settings
      if _logging_of(resolved) != _logging_of(base):
        configure_logging(resolved)
      await seed_personas(SqlitePersonaRepository(database))
      write_lock = asyncio.Lock()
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
      # Then the commands a crash left pending, from those statuses.
      recovery_trace = TraceRecorder(
        lambda: SqliteTraceRepository.open(
          lambda: open_database(resolved.database_path)
        )
      )
      try:
        await settle_pending_commands(
          SqliteRecoveryRepository(database), recovery_trace
        )
      finally:
        await recovery_trace.close()
      # And the directed questions left pending in an ended debate.
      await settle_terminal_questions(
        SqliteDirectedQuestionRepository(database), bus
      )
      knowledge = KnowledgeRuntime(
        resolved, SqliteDocumentRepository(database), write_lock
      )
      stack.push_async_callback(knowledge.close)
      # `none` builds only the disabled adapter: no path to the web.
      search_provider = build_search_provider(resolved)
      runner = DebateRunner(
        settings=resolved,
        inner_llm=build_inner_llm(resolved),
        sink=bus,
        checkpointer=checkpointer,
        retrieval_provider=knowledge.retrieval,
        chunk_lookup=knowledge,
        search_provider=search_provider,
      )
      stack.push_async_callback(runner.shutdown)
      commands = ModeratorCommandService(
        runner=runner,
        connect=lambda: open_database(resolved.database_path),
      )
      # Runs before the runner's shutdown: in-flight commands settle first.
      stack.push_async_callback(commands.shutdown)
      app.state.search_provider = search_provider
      app.state.settings = resolved
      app.state.settings_store = store
      app.state.database = database
      app.state.database_write_lock = write_lock
      app.state.knowledge = knowledge
      app.state.event_bus = bus
      app.state.runner = runner
      app.state.commands = commands
      yield

  app = FastAPI(title='Ágora', version='0.1.0', lifespan=lifespan)
  app.include_router(health.router)
  app.include_router(parties.router)
  app.include_router(debates.router)
  app.include_router(models.router)
  app.include_router(documents.router)
  app.include_router(debate_socket.router)
  app.include_router(analytics.router)
  app.include_router(exports.router)
  app.include_router(external_sources.router)
  app.include_router(settings_routes.router)
  return app


def _logging_of(settings: Settings) -> tuple[object, ...]:
  return (settings.log_level, settings.log_json_console)
