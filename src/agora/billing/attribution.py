"""Known cost attribution values: call purposes and system agent ids.

Every metered request carries `purpose` and `agent_id`. Participants
use their party id; Agora's own agents use the system ids below. The
metered client does not reject other values (attribution stays open for
new features), but diagnostics use these sets to tell system agents
from participants.
"""

PURPOSE_INTERVENTION = 'intervention'
PURPOSE_CLAIM_EXTRACTION = 'claim_extraction'
PURPOSE_FACT_CHECK = 'fact_check'
PURPOSE_COORDINATION = 'coordination'
PURPOSE_SUMMARY = 'summary'
# External web search requests (`agora.search`): priced per request, zero
# tokens; analytics keep them apart from LLM calls.
PURPOSE_SEARCH = 'search'

KNOWN_PURPOSES: frozenset[str] = frozenset(
  {
    PURPOSE_INTERVENTION,
    PURPOSE_CLAIM_EXTRACTION,
    PURPOSE_FACT_CHECK,
    PURPOSE_COORDINATION,
    PURPOSE_SUMMARY,
    PURPOSE_SEARCH,
  }
)

FACT_CHECKER_AGENT_ID = 'fact_checker'
COORDINATOR_AGENT_ID = 'coordinator'
SUMMARIZER_AGENT_ID = 'summarizer'

SYSTEM_AGENT_IDS: frozenset[str] = frozenset(
  {FACT_CHECKER_AGENT_ID, COORDINATOR_AGENT_ID, SUMMARIZER_AGENT_ID}
)


def is_system_agent(agent_id: str) -> bool:
  """Whether `agent_id` names one of Agora's own agents."""
  return agent_id in SYSTEM_AGENT_IDS
