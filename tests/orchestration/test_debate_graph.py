from pathlib import Path

from langchain_core.runnables import RunnableConfig

from agora.config import Settings
from agora.debate.models import Debate, DebateConfig
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.event_bus import EventBus
from agora.orchestration.graph import recursion_limit
from agora.orchestration.runner import DebateRunner
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.personas.seed import load_fictional_personas, seed_fictional_personas


def test_recursion_limit_covers_every_turn_of_every_round() -> None:
  assert recursion_limit(3, 10) == 3 * 24 + 10
  assert recursion_limit(1, 1) == 16


async def test_graph_state_is_checkpointed_by_debate_id(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path)
  conn = await open_database(settings.database_path)
  await apply_migrations(conn)
  await seed_fictional_personas(SqlitePersonaRepository(conn))
  party_ids = tuple(p.party.id for p in load_fictional_personas())[:2]
  await SqliteDebateRepository(conn).add(
    Debate(
      id='d1',
      topic='Tema',
      party_ids=party_ids,
      config=DebateConfig(rounds=2, max_words_per_intervention=20),
    )
  )
  await conn.close()

  async with open_checkpointer(settings.checkpoints_path) as saver:
    runner = DebateRunner(
      settings=settings,
      inner_llm=FakeLLM(responder=SpanishDebateResponder()),
      sink=EventBus(),
      checkpointer=saver,
    )
    await runner.start('d1')
    await runner.wait('d1')

  config: RunnableConfig = {'configurable': {'thread_id': 'd1'}}
  async with open_checkpointer(settings.checkpoints_path) as reopened:
    checkpoint = await reopened.aget_tuple(config)
    other = await reopened.aget_tuple({'configurable': {'thread_id': 'x'}})

  assert checkpoint is not None
  values = checkpoint.checkpoint['channel_values']
  assert values['done'] is True
  assert values['coordinator']['round_number'] == 2
  assert values['next_sequence'] > 2
  assert other is None
