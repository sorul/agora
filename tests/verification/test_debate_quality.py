"""Phase 6.1 fact-checking quality (brief §8, §13): evidence integrity of
cited passages, semantic deduplication with verdict reuse, the program
versus outcome distinction, claim selection rules and the shared passage
table of the verification request."""

import logging

import pytest
from tests.verification.conftest import (
  DEBATE,
  PARTICIPANTS,
  ChunkStore,
  Env,
  claim,
  extraction,
  intervention,
  verdict,
  verdicts,
)

from agora.debate.models import Intervention
from agora.knowledge.models import Citation
from agora.llm.fake import FakeLLM
from agora.verification.dedup import equivalent
from agora.verification.models import (
  ClaimKind,
  EvidenceRelation,
  VerificationStatus,
)
from agora.verification.prompts import build_extraction_messages
from agora.verification.service import RoundFactCheck

D21 = 'doc-d21'
CLAIM_9_QUOTE = (
  'se prohíbe abrir centros sin dotación presupuestaria y plantilla garantizada'
)
CLAIM_9_TEXT = (
  'El programa de PFN prohíbe abrir centros sin dotación presupuestaria '
  'y plantilla garantizada.'
)
SPEECH = (
  'En el programa de @PFN [F1], la medida consiste en abrir quirófanos en '
  'turno de tarde con prioridad para la sanidad pública [F1]. Asimismo, '
  f'{CLAIM_9_QUOTE} [F2].\n\nEn resumen, más quirófanos [F9].'
)
CITED = 'No Más Centros Sanitarios Fantasma: ninguna apertura sin financiación ni personal asegurados.'  # noqa: E501


def citation(index: int) -> Citation:
  return Citation(
    document_id=D21,
    chunk_id=f'{D21}:{index:04d}',
    filename=f'{D21}.txt',
    excerpt='extracto',
  )


def d21_corpus(env: Env) -> None:
  env.corpus.add(
    D21,
    'El programa propone abrir quirófanos con dotación presupuestaria '
    'suficiente.',
    party_id='pfn',
    index=68,
  )
  env.corpus.add(
    D21,
    'La plantilla garantizada del programa permite abrir más quirófanos.',
    party_id='pfn',
    index=69,
  )
  env.corpus.add(D21, CITED, party_id='pfn', index=71)


def speech() -> Intervention:
  return intervention('i3', 'pfn', SPEECH, sequence=1).model_copy(
    update={
      'citations': (citation(69), citation(71)),
      'invalid_citation_markers': ('[F9]',),
    }
  )


async def run_round(
  env: Env,
  llm: FakeLLM,
  *items: Intervention,
  round_number: int = 1,
  store: bool = True,
  **kw: object,
) -> RoundFactCheck:
  stored = await env.store(*items) if store else list(items)
  return await env.checker(llm, **kw).verify_round(
    debate_id=DEBATE,
    round_number=round_number,
    question='¿Cómo mejorar la sanidad?',
    interventions=stored,
    participants=PARTICIPANTS,
  )


def claim_9() -> dict[str, object]:
  return claim(
    'i3', CLAIM_9_QUOTE, 'party_position', text=CLAIM_9_TEXT, target='pfn'
  )


async def test_claim_9_cited_passage_reaches_the_verifier(env: Env) -> None:
  d21_corpus(env)
  chunks = ChunkStore(env.corpus)
  llm = FakeLLM(
    [
      extraction(claim_9()),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  result = await run_round(
    env, llm, speech(), max_passages_per_claim=2, chunks=chunks
  )

  request = llm.requests[1].messages[1].content
  assert 'Centros Sanitarios Fantasma' in request
  assert chunks.calls == [f'{D21}:0071']
  [item] = result.claims
  assert item.verdict is not None
  assert item.verdict.status is VerificationStatus.SUPPORTED
  assert [(e.marker, e.chunk_id) for e in item.verdict.evidence] == [
    ('E1', f'{D21}:0071')
  ]


async def test_claim_9_was_missed_by_claim_text_retrieval(env: Env) -> None:
  # The defect reproduced: without the cited chunk the claim text alone
  # retrieves other passages of the same program.
  d21_corpus(env)
  llm = FakeLLM(
    [
      extraction(claim_9()),
      verdicts(verdict('A1', 'insufficient_evidence', uncertainty='high')),
    ]
  )
  plain = speech().model_copy(update={'citations': ()})

  await run_round(env, llm, plain, max_passages_per_claim=2)

  assert (
    'Centros Sanitarios Fantasma' not in llm.requests[1].messages[1].content
  )


async def test_cited_passage_without_chunk_lookup_uses_its_document(
  env: Env,
) -> None:
  d21_corpus(env)
  llm = FakeLLM(
    [
      extraction(claim_9()),
      verdicts(verdict('A1', 'insufficient_evidence', uncertainty='high')),
    ]
  )

  await run_round(env, llm, speech(), max_passages_per_claim=2)

  assert 'Centros Sanitarios Fantasma' in llm.requests[1].messages[1].content


async def test_a_citation_never_forces_a_verdict(env: Env) -> None:
  d21_corpus(env)
  llm = FakeLLM(
    [
      extraction(claim_9()),
      verdicts(
        verdict(
          'A1', 'insufficient_evidence', ('E1', 'context'), uncertainty='high'
        )
      ),
    ]
  )

  result = await run_round(
    env, llm, speech(), max_passages_per_claim=2, chunks=ChunkStore(env.corpus)
  )

  [item] = result.claims
  assert item.verdict is not None
  assert item.verdict.status is VerificationStatus.INSUFFICIENT_EVIDENCE
  # The prompt never tells the verifier which passage the speaker cited.
  assert 'citado' not in llm.requests[1].messages[1].content


async def test_fact_check_retrieval_is_logged(
  env: Env, caplog: pytest.LogCaptureFixture
) -> None:
  d21_corpus(env)
  llm = FakeLLM(
    [
      extraction(claim_9()),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  with caplog.at_level(logging.INFO, logger='agora.verification.service'):
    await run_round(
      env,
      llm,
      speech(),
      max_passages_per_claim=2,
      chunks=ChunkStore(env.corpus),
    )

  [record] = [
    r
    for r in caplog.records
    if getattr(r, 'event', '') == 'fact_check.retrieval'
  ]
  data = vars(record)
  assert data['debate_id'] == DEBATE
  assert data['cited_chunk_ids'] == [f'{D21}:0071']
  passages = data['passages']
  assert passages[0] == {
    'chunk_id': f'{D21}:0071',
    'origin': 'cited',
    'score': None,
  }
  assert passages[1]['origin'] == 'retrieved'
  assert isinstance(passages[1]['score'], float)
  assert 'Fantasma' not in record.getMessage()


async def test_cited_passages_respect_the_passage_limits(env: Env) -> None:
  d21_corpus(env)
  llm = FakeLLM(
    [
      extraction(claim_9()),
      verdicts(verdict('A1', 'insufficient_evidence', uncertainty='high')),
    ]
  )

  await run_round(
    env, llm, speech(), max_passages_per_claim=1, chunks=ChunkStore(env.corpus)
  )

  request = llm.requests[1].messages[1].content
  assert 'Centros Sanitarios Fantasma' in request
  assert 'quirófanos con dotación' not in request


# Semantic deduplication.

DUP_A = (
  'Democracia propone prohibir abrir centros sanitarios sin dotación '
  'presupuestaria y plantilla garantizada.'
)
DUP_B = (
  'El programa de Democracia prohíbe abrir centros sanitarios sin '
  'dotación presupuestaria ni plantilla garantizada.'
)


@pytest.mark.parametrize(
  ('a', 'b', 'kind', 'same'),
  [
    (DUP_A, DUP_B, ClaimKind.PARTY_POSITION, True),
    (
      'El PP propone una aportación estatal del 50% del coste.',
      'El PP propone una aportación estatal del 40% del coste.',
      ClaimKind.PARTY_POSITION,
      False,
    ),
    (
      'El paro bajó en España.',
      'El paro no bajó en España.',
      ClaimKind.FACTUAL,
      False,
    ),
    (
      'El programa de 2026 del PP propone crear un fondo de enfermedades '
      'raras.',
      'El PP propone crear un fondo de enfermedades raras.',
      ClaimKind.PARTY_POSITION,
      True,
    ),
    (
      'El paro bajó un 3% en 2024.',
      'El paro bajó un 3%.',
      ClaimKind.FACTUAL,
      False,
    ),
    (
      'El PP propone abrir quirófanos por la tarde.',
      'El PP rechaza abrir quirófanos por la tarde.',
      ClaimKind.PARTY_POSITION,
      False,
    ),
  ],
)
def test_equivalent_claims(a: str, b: str, kind: ClaimKind, same: bool) -> None:
  assert equivalent(a, b, kind) is same
  assert equivalent(b, a, kind) is same


def position(intervention_id: str, quote: str) -> dict[str, object]:
  return claim(intervention_id, quote, 'party_position', target='pfn')


async def test_near_duplicates_in_a_round_share_one_verification(
  env: Env,
) -> None:
  env.corpus.add(D21, CITED, party_id='pfn', index=71)
  env.corpus.add(
    D21,
    'Prohibir abrir centros sanitarios sin dotación presupuestaria.',
    party_id='pfn',
    index=72,
  )
  llm = FakeLLM(
    [
      extraction(position('i1', DUP_A), position('i2', DUP_B)),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  result = await run_round(
    env,
    llm,
    intervention('i1', 'pfn', DUP_A, sequence=1),
    intervention('i2', 'pfn', DUP_B, sequence=2),
  )

  request = llm.requests[1].messages[1].content
  assert request.count('<afirmacion ') == 1
  assert [c.claim.intervention_id for c in result.claims] == ['i1', 'i2']
  first, second = (c.verdict for c in result.claims)
  assert first is not None and second is not None
  assert first.status is second.status is VerificationStatus.SUPPORTED
  assert first.evidence == second.evidence
  stored = await env.repo.list_claims(DEBATE)
  assert [c.claim.intervention_id for c in stored] == ['i1', 'i2']
  assert [c.claim.text for c in stored] == [DUP_A, DUP_B]


async def test_different_numbers_are_verified_separately(env: Env) -> None:
  a = 'PFN propone una aportación estatal del 50% del coste de dependencia.'
  b = 'PFN propone una aportación estatal del 40% del coste de dependencia.'
  env.corpus.add(D21, a, party_id='pfn', index=1)
  llm = FakeLLM(
    [
      extraction(position('i1', a), position('i2', b)),
      verdicts(
        verdict('A1', 'supported', ('E1', 'supports')),
        verdict('A2', 'contradicted', ('E1', 'contradicts')),
      ),
    ]
  )

  result = await run_round(
    env,
    llm,
    intervention('i1', 'pfn', a, sequence=1),
    intervention('i2', 'pfn', b, sequence=2),
  )

  assert llm.requests[1].messages[1].content.count('<afirmacion ') == 2
  assert [c.verdict.status for c in result.claims if c.verdict] == [
    VerificationStatus.SUPPORTED,
    VerificationStatus.CONTRADICTED,
  ]


async def test_equivalent_claim_of_an_earlier_round_reuses_its_verdict(
  env: Env,
) -> None:
  env.corpus.add(
    D21,
    'Prohibir abrir centros sanitarios sin dotación presupuestaria.',
    party_id='pfn',
    index=72,
  )
  llm = FakeLLM(
    [
      extraction(position('i1', DUP_A)),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
      extraction(position('i2', DUP_B)),
    ]
  )
  first = await run_round(
    env, llm, intervention('i1', 'pfn', DUP_A, sequence=1)
  )

  second = await run_round(
    env,
    llm,
    intervention('i2', 'pfn', DUP_B, sequence=2, round_number=2),
    round_number=2,
  )

  assert len(llm.requests) == 3  # no second verification call
  reused = second.claims[0].verdict
  assert reused is not None
  assert reused.from_cache is True
  assert reused.status is VerificationStatus.SUPPORTED
  assert first.claims[0].verdict is not None
  assert reused.cache_key == first.claims[0].verdict.cache_key
  stored = await env.repo.list_claims(DEBATE)
  assert [(c.claim.intervention_id, c.claim.text) for c in stored] == [
    ('i1', DUP_A),
    ('i2', DUP_B),
  ]
  # The extractor sees the earlier proposition so it can skip it.
  assert DUP_A in llm.requests[2].messages[1].content


async def test_reuse_needs_unchanged_evidence(env: Env) -> None:
  env.corpus.add(
    D21,
    'Prohibir abrir centros sanitarios sin dotación presupuestaria.',
    party_id='pfn',
    index=72,
  )
  # Never retrieved by the claim's words: only its citation brings it.
  env.corpus.add(
    D21,
    'Ninguna apertura sin financiación ni personal asegurados.',
    party_id='pfn',
    index=73,
  )
  llm = FakeLLM(
    [
      extraction(position('i1', DUP_A)),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
      extraction(position('i2', DUP_B)),
      verdicts(verdict('A1', 'supported', ('E2', 'supports'))),
    ]
  )
  await run_round(env, llm, intervention('i1', 'pfn', DUP_A, sequence=1))
  later = intervention(
    'i2', 'pfn', f'{DUP_B} [F1]', sequence=2, round_number=2
  ).model_copy(update={'citations': (citation(73),)})

  second = await run_round(
    env, llm, later, round_number=2, chunks=ChunkStore(env.corpus)
  )

  assert len(llm.requests) == 4  # new cited evidence: verified again
  assert second.claims[0].verdict is not None
  assert second.claims[0].verdict.from_cache is False


# Program versus outcome.


async def test_a_program_never_proves_a_factual_outcome(env: Env) -> None:
  text = 'Abrir quirófanos por la tarde reducirá las listas de espera.'
  env.corpus.add(
    D21,
    'Abrir quirófanos por la tarde reducirá las listas de espera.',
    party_id='pfn',
  )
  llm = FakeLLM(
    [
      extraction(claim('i1', text, 'factual')),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  result = await run_round(
    env, llm, intervention('i1', 'pfn', text, sequence=1)
  )

  found = result.claims[0].verdict
  assert found is not None
  assert found.status is VerificationStatus.INSUFFICIENT_EVIDENCE
  assert [e.relation for e in found.evidence] == [EvidenceRelation.CONTEXT]
  assert 'programa' in found.explanation


async def test_a_program_still_proves_its_own_proposal(env: Env) -> None:
  text = 'PFN propone abrir quirófanos por la tarde.'
  env.corpus.add(D21, 'Abriremos quirófanos por la tarde.', party_id='pfn')
  llm = FakeLLM(
    [
      extraction(position('i1', text)),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  result = await run_round(
    env, llm, intervention('i1', 'pfn', text, sequence=1)
  )

  found = result.claims[0].verdict
  assert found is not None
  assert found.status is VerificationStatus.SUPPORTED


async def test_reference_material_still_proves_factual_claims(env: Env) -> None:
  text = 'El paro bajó un 3 % en 2024.'
  env.corpus.add(
    'doc-ine',
    'El paro bajó un 3 % en 2024.',
    party_id=None,
    source_type='reference',
  )
  llm = FakeLLM(
    [
      extraction(claim('i1', text)),
      verdicts(verdict('A1', 'supported', ('E1', 'supports'))),
    ]
  )

  result = await run_round(
    env, llm, intervention('i1', 'pfn', text, sequence=1)
  )

  found = result.claims[0].verdict
  assert found is not None
  assert found.status is VerificationStatus.SUPPORTED


# Claim selection.


def test_extraction_prompt_prioritizes_meaningful_claims() -> None:
  system, user = build_extraction_messages(
    question='q',
    round_number=2,
    interventions=[],
    parties=[('pfn', 'PFN')],
    max_claims_per_intervention=3,
    known_claims=['PFN propone abrir quirófanos por la tarde.'],
  )

  text = system.content
  for fragment in (
    'cuantitativas',
    'resultados de políticas',
    'otros partidos',
    'preguntas retóricas',
    'ya verificadas',
    'difícil de comprobar',
    'no establece que la medida',
  ):
    assert fragment in text
  assert 'PFN propone abrir quirófanos por la tarde.' in user.content
  assert '<afirmaciones_previas>' in user.content


def test_extraction_prompt_without_known_claims_has_no_block() -> None:
  _, user = build_extraction_messages(
    question='q',
    round_number=1,
    interventions=[],
    parties=[('pfn', 'PFN')],
    max_claims_per_intervention=3,
  )

  assert '<afirmaciones_previas>' not in user.content


# Shared passage table.


async def test_each_passage_is_rendered_once_per_request(env: Env) -> None:
  shared = 'El programa de PFN abre quirófanos por la tarde y blinda ingresos.'
  env.corpus.add(D21, shared, party_id='pfn')
  a = 'PFN propone abrir quirófanos por la tarde.'
  b = 'PFN blinda los ingresos del alquiler de quirófanos.'
  llm = FakeLLM(
    [
      extraction(position('i1', a), position('i2', b)),
      verdicts(
        verdict('A1', 'supported', ('E1', 'supports')),
        verdict('A2', 'supported', ('E1', 'supports')),
      ),
    ]
  )

  result = await run_round(
    env,
    llm,
    intervention('i1', 'pfn', a, sequence=1),
    intervention('i2', 'pfn', b, sequence=2),
  )

  request = llm.requests[1].messages[1].content
  assert request.count(shared) == 1
  assert request.count('<afirmacion ') == 2
  for item in result.claims:
    assert item.verdict is not None
    assert [(e.marker, e.chunk_id) for e in item.verdict.evidence] == [
      ('E1', f'{D21}:0000')
    ]


async def test_markers_of_another_claim_are_dropped(env: Env) -> None:
  env.corpus.add(D21, 'Quirófanos abiertos por la tarde.', party_id='pfn')
  env.corpus.add(
    'doc-ufs',
    'Ingresos del alquiler blindados por ley.',
    party_id='ufs',
    index=1,
  )
  a = 'PFN propone quirófanos abiertos por la tarde.'
  b = 'UFS propone ingresos del alquiler blindados por ley.'
  llm = FakeLLM(
    [
      extraction(
        position('i1', a),
        claim('i2', b, 'party_position', target='ufs'),
      ),
      verdicts(
        verdict('A1', 'supported', ('E1', 'supports')),
        # E1 belongs to A1 only: it must not become evidence of A2.
        verdict('A2', 'supported', ('E1', 'supports'), ('E2', 'supports')),
      ),
    ]
  )

  result = await run_round(
    env,
    llm,
    intervention('i1', 'pfn', a, sequence=1),
    intervention('i2', 'ufs', b, sequence=2),
  )

  second = result.claims[1].verdict
  assert second is not None
  assert [(e.marker, e.chunk_id) for e in second.evidence] == [
    ('E1', 'doc-ufs:0001')
  ]
