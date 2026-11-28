"""Prompt size of every LLM role on a fixed FakeLLM documentary debate.

A deterministic measurement (no paid call): the debate runs over the
real local stack (hashing embedder, Qdrant local mode, SQLite under
`tmp_path`) and every request the fake receives is measured by purpose.
`BASELINE` holds the sizes measured before the Phase 5 T8 optimizations,
raised once for the Phase 6.1 prompt rules; the run must never exceed
them, so prompts can only shrink.
"""

import hashlib
import json
from collections import defaultdict

from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest
from agora.orchestration.hybrid_coordinator import (
  build_brief,
  coordinator_messages,
)
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import (
  PARTY_A,
  PARTY_B,
  PERSONAS,
  PROGRAM_A,
  Env,
)

env = documentary.env

CHARS_PER_TOKEN = 4
TOPIC = '¿Cómo mejorar el acceso a la vivienda?'

# purpose -> (calls, total prompt chars, largest prompt chars), measured
# on this fixture before the T8 prompt dedup (the T8 caches leave prompt
# text unchanged), then raised once by Phase 6.1 for its intended prompt
# rules (T1 speaker «Cómo intervenir» and epistemic categories, T3
# claim priorities, `<afirmaciones_previas>` and the proposal/outcome
# rule). Previous values: claim_extraction (3, 8939, 3063), coordination
# (1, 1885, 1885), fact_check (3, 10098, 3366), intervention (9, 55176,
# 7679); summary is unchanged.
BASELINE: dict[str, tuple[int, int, int]] = {
  'claim_extraction': (3, 12058, 4086),
  'coordination': (1, 1886, 1886),
  'fact_check': (3, 11268, 3756),
  'intervention': (9, 63443, 8632),
  'summary': (1, 3368, 3368),
}


class StableResponder(SpanishDebateResponder):
  """Turn texts depend on the call count and speaker only, never on the
  prompt, so shrinking a prompt cannot change what is said later."""

  def _seed(self, request: LLMRequest) -> int:
    speaker = request.metadata.get('agent_id', '')
    digest = hashlib.sha256(f'{self._calls}|{speaker}'.encode())
    return int.from_bytes(digest.digest()[:8], 'big')


def grounded_llm() -> FakeLLM:
  """The stable fake, but every extracted claim restates programme A as
  party A's position, so claims find evidence and reach the verification
  call."""
  debate = StableResponder()

  def respond(request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'claim_extraction':
      return debate(request)
    data = json.loads(debate(request))
    for claim in data['claims']:
      # A position: a program never proves a factual claim (brief §8).
      claim.update(
        kind='party_position', text=PROGRAM_A, target_party_id=PARTY_A
      )
    return json.dumps(data, ensure_ascii=False)

  return FakeLLM(responder=respond)


def prompt_chars(request: LLMRequest) -> int:
  return sum(len(m.content) for m in request.messages)


def measure(requests: list[LLMRequest]) -> dict[str, tuple[int, int, int]]:
  sizes: dict[str, list[int]] = defaultdict(list)
  for request in requests:
    sizes[request.metadata.get('purpose', '?')].append(prompt_chars(request))
  return {p: (len(s), sum(s), max(s)) for p, s in sorted(sizes.items())}


async def test_prompt_sizes_never_exceed_the_baseline(env: Env) -> None:
  await env.create(
    memory_recent_interventions=2,
    parallel_openings=False,
  )
  llm = grounded_llm()

  transcript = await env.run(llm, env.provider, rounds=3)

  measured = measure(llm.requests)
  acronyms = {p.party.id: p.party.acronym for p in PERSONAS}
  coordinator = coordinator_messages(
    build_brief(
      topic=TOPIC,
      transcript=transcript,
      participants={k: acronyms[k] for k in (PARTY_A, PARTY_B)},
      candidates=(PARTY_A, PARTY_B),
      challenges=(),
    )
  )
  size = sum(len(m.content) for m in coordinator)
  measured['coordination'] = (1, size, size)
  for purpose, (calls, total, largest) in measured.items():
    print(
      f'{purpose}: calls={calls} chars={total} max={largest}'
      f' tokens~{total // CHARS_PER_TOKEN}'
    )
  for purpose, (_, total, largest) in BASELINE.items():
    assert purpose in measured
    assert measured[purpose][1] <= total
    assert measured[purpose][2] <= largest
