"""Minimal debate graph: one opening statement per speaker."""

from langgraph.graph import END, START, StateGraph

from agora.llm.ports import ChatMessage, LLMClient, LLMRequest
from agora.orchestration.state import DebateGraphState, Turn

# Placeholder prompt; personas and party programmes arrive in later phases.
OPENING_SYSTEM_PROMPT = (
  'Eres el portavoz ficticio de un partido político español en un debate '
  'público. Defiende las posiciones de tu partido con respeto, claridad y '
  'brevedad, sin hacerte pasar por ninguna persona real.'
)


def build_debate_graph(llm: LLMClient) -> StateGraph[DebateGraphState]:
  """Return the uncompiled graph; callers compile it with a checkpointer."""

  async def opening(state: DebateGraphState) -> dict[str, list[Turn]]:
    turns: list[Turn] = []
    for speaker_id in state['speaker_ids']:
      response = await llm.complete(
        LLMRequest(
          messages=(
            ChatMessage(role='system', content=OPENING_SYSTEM_PROMPT),
            ChatMessage(
              role='user',
              content=(
                f'Tema del debate: {state["topic"]}. '
                f'Haz tu declaración inicial como portavoz de {speaker_id}.'
              ),
            ),
          ),
          metadata={'agent_id': speaker_id, 'purpose': 'opening'},
        )
      )
      turns.append(
        {
          'speaker_id': speaker_id,
          'kind': 'opening',
          'content': response.content,
        }
      )
    return {'turns': turns}

  graph = StateGraph(DebateGraphState)
  graph.add_node('opening', opening)
  graph.add_edge(START, 'opening')
  graph.add_edge('opening', END)
  return graph
