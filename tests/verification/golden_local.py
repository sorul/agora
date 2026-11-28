"""A fixed local-only fact-check scenario whose prompts and verdicts are
hashed, to prove a debate without web search behaves exactly as before
web search existed (the digest was computed on the pre-T8 code)."""

import hashlib
import json

from tests.verification.conftest import (
  DEBATE,
  PARTICIPANTS,
  Env,
  claim,
  extraction,
  intervention,
  verdict,
  verdicts,
)

from agora.llm.fake import FakeLLM

GOLDEN_DIGEST = (
  '73a3512a63ba27f060ea589646b938037c20bd65f134fe2f71216c4245f4bf16'
)
SPEAKER_DIGEST = (
  '3e2c7c27a278933da9fada7fb89908972a9c6f53adc8ed7a7255df8f4a5df0e8'
)

CONTENT = (
  'El paro bajó un 3 % en 2024. La ley de vivienda de 2023 limita el '
  'alquiler [W1]. Creo que vamos bien.'
)


def script() -> FakeLLM:
  return FakeLLM(
    [
      extraction(
        claim('i1', 'El paro bajó un 3 % en 2024'),
        claim('i1', 'La ley de vivienda de 2023 limita el alquiler'),
        claim('i1', 'Creo que vamos bien', 'opinion'),
      ),
      verdicts(
        verdict('A1', 'supported', ('E1', 'supports')),
        verdict('A2', 'contradicted', ('E1', 'contradicts'), ('W1', 'context')),
      ),
    ]
  )


async def local_digest(env: Env, **checker: object) -> str:
  """Digest of every prompt and verdict of the scenario."""
  env.corpus.add(
    'doc-a',
    'Según la estadística oficial, el paro bajó un 3 % en 2024.',
    party_id=None,
    source_type='reference',
  )
  env.corpus.add(
    'doc-b',
    'La ley de vivienda de 2023 no limita el alquiler en todo el país.',
    party_id=None,
    source_type='reference',
  )
  llm = script()
  items = await env.store(intervention('i1', 'pfn', CONTENT, sequence=1))
  result = await env.checker(llm, **checker).verify_round(
    debate_id=DEBATE,
    round_number=1,
    question='¿Cómo crear empleo?',
    interventions=items,
    participants=PARTICIPANTS,
  )
  payload = {
    'prompts': [[m.content for m in r.messages] for r in llm.requests],
    'verdicts': [
      None
      if c.verdict is None
      else c.verdict.model_dump(
        mode='json',
        include={'status', 'explanation', 'uncertainty', 'flags'},
      )
      | {
        'evidence': [
          [e.marker, e.chunk_id, e.relation.value] for e in c.verdict.evidence
        ]
      }
      for c in result.claims
    ],
  }
  raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
  return hashlib.sha256(raw.encode()).hexdigest()


def speaker_digest() -> str:
  """Digest of a speaker prompt with local passages (one containing a
  `[W1]`-like text) and an earlier turn citing `[W1]`."""
  from datetime import UTC, datetime

  from agora.debate.models import Intervention, InterventionKind
  from agora.knowledge.models import Chunk, RetrievedPassage
  from agora.orchestration.grounding import number_passages
  from agora.orchestration.prompts import (
    TurnContext,
    build_documentary_messages,
  )
  from agora.personas.seed import load_personas

  personas = load_personas()
  evidence = number_passages(
    [
      RetrievedPassage(
        chunk=Chunk(
          chunk_id='doc-a:0000',
          document_id='doc-a',
          index=0,
          text='El paro bajó [W1] según [F2] la estadística.',
        ),
        score=0.9,
        filename='programa.pdf',
        party_id=personas[0].party.id,
        source_type='party_program',
      )
    ]
  )
  recent = [
    Intervention(
      id='i0',
      debate_id='d1',
      round_number=1,
      sequence=1,
      speaker_id=personas[1].party.id,
      kind=InterventionKind.OPENING,
      content='Según [W1] y [F1], sí.',
      created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
  ]
  messages = build_documentary_messages(
    question='¿Cuál es la tasa de paro?',
    speaker=personas[0],
    participants=personas,
    recent=recent,
    turn=TurnContext(round_number=1, is_opening=False),
    max_words=120,
    evidence=evidence,
  )
  raw = json.dumps([m.content for m in messages], ensure_ascii=False)
  return hashlib.sha256(raw.encode()).hexdigest()
