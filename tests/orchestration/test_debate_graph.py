from pathlib import Path
from types import SimpleNamespace

from langchain_core.runnables import RunnableConfig

from agora.config import Settings
from agora.debate.models import Debate, DebateConfig
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.graph import RECURSION_LIMIT
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.seed import load_personas, seed_personas
from tests.orchestration.test_runner import RecordingBus, run_until


def test_recursion_limit_does_not_bound_the_rounds_of_a_debate() -> None:
  # A debate has no round or turn limit: only `stop` or the budget end it.
  assert RECURSION_LIMIT >= 1_000_000


async def test_graph_state_is_checkpointed_by_debate_id(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path)
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  await seed_personas(SqlitePersonaRepository(conn))
  party_ids = tuple(p.party.id for p in load_personas())[:2]
  await SqliteDebateRepository(conn).add(
    Debate(
      id='d1',
      topic='Tema',
      party_ids=party_ids,
      config=DebateConfig(max_words_per_intervention=20),
    )
  )
  await conn.close()

  bus = RecordingBus()
  async with open_checkpointer(settings.checkpoints_path) as saver:
    runner = DebateRunner(
      settings=settings,
      inner_llm=FakeLLM(responder=SpanishDebateResponder()),
      sink=bus,
      checkpointer=saver,
    )
    await runner.start('d1')
    await run_until(SimpleNamespace(bus=bus), runner, rounds=1)

  config: RunnableConfig = {'configurable': {'thread_id': 'd1'}}
  async with open_checkpointer(settings.checkpoints_path) as reopened:
    checkpoint = await reopened.aget_tuple(config)
    other = await reopened.aget_tuple({'configurable': {'thread_id': 'x'}})

  assert checkpoint is not None
  values = checkpoint.checkpoint['channel_values']
  assert 'done' not in values
  assert values['coordinator']['round_number'] >= 1
  assert values['next_sequence'] > 2
  assert other is None
