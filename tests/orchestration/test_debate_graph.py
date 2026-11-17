from pathlib import Path

from langchain_core.runnables import RunnableConfig

from agora.llm.fake import FakeLLM
from agora.orchestration.checkpointing import open_checkpointer
from agora.orchestration.graph import build_debate_graph
from agora.orchestration.state import DebateGraphState


def initial_state() -> DebateGraphState:
  return {
    'debate_id': 'debate-1',
    'topic': 'Política de vivienda',
    'speaker_ids': ['psoe', 'pp'],
    'turns': [],
  }


async def test_opening_node_asks_each_speaker_in_order(tmp_path: Path) -> None:
  llm = FakeLLM(['Apertura del PSOE', 'Apertura del PP'])
  config: RunnableConfig = {'configurable': {'thread_id': 'debate-1'}}

  async with open_checkpointer(tmp_path / 'checkpoints.db') as saver:
    graph = build_debate_graph(llm).compile(checkpointer=saver)
    result = await graph.ainvoke(initial_state(), config)

  assert result['turns'] == [
    {'speaker_id': 'psoe', 'kind': 'opening', 'content': 'Apertura del PSOE'},
    {'speaker_id': 'pp', 'kind': 'opening', 'content': 'Apertura del PP'},
  ]
  assert [r.metadata['agent_id'] for r in llm.requests] == ['psoe', 'pp']
  system = llm.requests[0].messages[0]
  assert system.role == 'system'
  assert system.content.startswith('Eres el portavoz ficticio')
  assert 'Política de vivienda' in llm.requests[0].messages[-1].content


async def test_state_is_recovered_from_a_new_checkpointer(
  tmp_path: Path,
) -> None:
  path = tmp_path / 'checkpoints.db'
  config: RunnableConfig = {'configurable': {'thread_id': 'debate-1'}}

  async with open_checkpointer(path) as saver:
    graph = build_debate_graph(FakeLLM(['A', 'B'])).compile(checkpointer=saver)
    await graph.ainvoke(initial_state(), config)

  async with open_checkpointer(path) as reopened:
    graph = build_debate_graph(FakeLLM()).compile(checkpointer=reopened)
    snapshot = await graph.aget_state(config)
    other = await graph.aget_state({'configurable': {'thread_id': 'other'}})

  assert snapshot.values['topic'] == 'Política de vivienda'
  assert [turn['content'] for turn in snapshot.values['turns']] == ['A', 'B']
  assert snapshot.next == ()
  assert other.values == {}
