"""FastAPI dependencies resolving resources stored on `app.state`.

`database` is one aiosqlite connection shared by request handlers.
aiosqlite runs its operations one at a time, but repositories commit (or
roll back) per method, so two concurrent writes on the same connection
could commit or roll back each other's work. Request handlers only write
when creating a debate or changing documents (through `KnowledgeRuntime`),
under `database_write_lock`; debates write through their own connection
inside `DebateRunner`. Setting overrides (`settings_store`) are written
under the same lock.
"""

import asyncio
from typing import cast

import aiosqlite
from fastapi import Request

from agora.config import Settings
from agora.knowledge.runtime import KnowledgeRuntime
from agora.orchestration.runner import DebateRunner
from agora.search.ports import SearchProvider
from agora.settings_store.service import SettingsStore


def get_database(request: Request) -> aiosqlite.Connection:
  return cast(aiosqlite.Connection, request.app.state.database)


def get_app_settings(request: Request) -> Settings:
  return cast(Settings, request.app.state.settings)


def get_write_lock(request: Request) -> asyncio.Lock:
  return cast(asyncio.Lock, request.app.state.database_write_lock)


def get_knowledge(request: Request) -> KnowledgeRuntime:
  return cast(KnowledgeRuntime, request.app.state.knowledge)


def get_runner(request: Request) -> DebateRunner:
  return cast(DebateRunner, request.app.state.runner)


def get_settings_store(request: Request) -> SettingsStore:
  return cast(SettingsStore, request.app.state.settings_store)


def get_search_provider(request: Request) -> SearchProvider:
  """The configured search adapter (the disabled one by default)."""
  return cast(SearchProvider, request.app.state.search_provider)
