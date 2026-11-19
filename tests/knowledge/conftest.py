"""Fixtures wiring the real local stack: SQLite, Qdrant local mode and the
deterministic hashing embedder, all under `tmp_path`."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tests.knowledge.stack import Stack, open_stack


@pytest.fixture
async def stack(tmp_path: Path) -> AsyncIterator[Stack]:
  opened = await open_stack(tmp_path)
  try:
    yield opened
  finally:
    await opened.close()
