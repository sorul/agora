"""Hybrid memory summaries: epistemic validation, deterministic sections,
rendering, and the keeper's incremental updates, rejection fallback,
restart recovery and cancellation (FakeLLM, SQLite under `tmp_path`)."""

import asyncio
import json
from collections.abc import Sequence

import pytest

from agora.debate.challenges import Challenge
from agora.debate.models import Intervention, InterventionKind
from agora.debate.summaries import MemorySummary, SummaryItem, SummaryStatus
from agora.knowledge.models import Citation
from agora.llm.fake import FakeLLM
from agora.llm.fake_summary import FakeSummaryResponder, SummaryMode
from agora.llm.ports import LLMRequest
from agora.orchestration.memory_keeper import (
  MemoryKeeper,
  SummaryConfig,
  older_turns,
)
from agora.orchestration.prompts import SUMMARY_HEADER
from agora.orchestration.summary import (
  Ledger,
  RenderContext,
  SummaryRejectedError,
  enforce_category,
  fit,
  ground_draft,
  ground_facts,
  parse_draft,
  render_summary,
)
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.memory_summary_repository import (
  SqliteMemorySummaryRepository,
)
from agora.persistence.sqlite.transaction import SqliteUnitOfWork
from agora.verification.models import (
  Claim,
  ClaimKind,
  ClaimResolution,
  ClaimVerdict,
  EvidenceRef,
  EvidenceRelation,
  InterventionCorrection,
  Uncertainty,
  VerificationStatus,
  VerifiedClaim,
)
from tests.orchestration import test_runner
from tests.orchestration.test_runner import PARTY_IDS, Env

env = test_runner.env

A, B = PARTY_IDS[:2]
ACRONYMS = {A: 'AAA', B: 'BBB'}


def turn(
  n: int,
  speaker: str = A,
  *,
  content: str | None = None,
  kind: InterventionKind = InterventionKind.REPLY,
  citations: tuple[Citation, ...] = (),
) -> Intervention:
  return Intervention(
    id=f'i{n}',
    debate_id='d1',
    round_number=1,
    sequence=n,
    speaker_id=speaker,
    kind=kind,
    content=content or f'Argumento número {n} sobre vivienda.',
    citations=citations,
  )


def transcript(count: int) -> list[Intervention]:
  return [turn(n, A if n % 2 else B) for n in range(1, count + 1)]


def verified(
  n: int,
  status: VerificationStatus,
  *,
  intervention: str | None = None,
  resolution: ClaimResolution = ClaimResolution.OPEN,
) -> VerifiedClaim:
  claim = Claim(
    id=f'clm-{n:016x}',
    debate_id='d1',
    round_number=1,
    intervention_id=intervention or f'i{n}',
    speaker_id=A,
    kind=ClaimKind.FACTUAL,
    quote=f'cita {n}',
    text=f'Afirmación {n}',
  )
  relation = {
    VerificationStatus.SUPPORTED: EvidenceRelation.SUPPORTS,
    VerificationStatus.CONTRADICTED: EvidenceRelation.CONTRADICTS,
  }.get(status)
  evidence = (
    ()
    if relation is None
    else (
      EvidenceRef(
        marker='E1',
        document_id='doc',
        chunk_id='doc:0',
        filename='doc.txt',
        excerpt='texto',
        relation=relation,
      ),
    )
  )
  return VerifiedClaim(
    claim=claim,
    verdict=ClaimVerdict(
      claim_id=claim.id,
      status=status,
      explanation='Explicación.',
      uncertainty=Uncertainty.LOW,
      evidence=evidence,
    ),
    resolution=resolution,
  )


def draft(*items: dict[str, object], party: str = 'AAA') -> str:
  return json.dumps({'positions': [{'party': party, 'items': list(items)}]})


def item(
  ids: Sequence[str], category: str = 'opinion', **extra: object
) -> dict[str, object]:
  return {
    'text': 'Defiende más vivienda pública.',
    'intervention_ids': list(ids),
    'category': category,
    **extra,
  }


# --- epistemic validation ---------------------------------------------


def test_documented_needs_a_supported_claim() -> None:
  statuses = Ledger(
    claims=[verified(1, VerificationStatus.SUPPORTED)]
  ).statuses()

  assert enforce_category('documented', ['i1'], statuses) == 'documented'
  assert enforce_category('documented', ['i2'], statuses) == 'unverified'
  assert enforce_category('contradicted', ['i1'], statuses) == 'unverified'
  assert enforce_category('opinion', ['i2'], statuses) == 'opinion'


def test_unsupported_categories_are_downgraded_to_unverified() -> None:
  ledger = Ledger(
    claims=[
      verified(1, VerificationStatus.SUPPORTED),
      verified(2, VerificationStatus.CONTRADICTED),
      verified(3, VerificationStatus.INSUFFICIENT_EVIDENCE),
    ]
  )
  answer = draft(
    item(['i1'], 'documented'),
    item(['i2'], 'contradicted'),
    item(['i3'], 'documented'),
    item(['i4'], 'contradicted'),
  )

  grounded = ground_draft(
    parse_draft(answer),
    range_turns=transcript(4),
    acronyms=ACRONYMS,
    ledger=ledger,
  )

  [position] = grounded.positions
  assert [i.category for i in position.items] == [
    'documented',
    'contradicted',
    'unverified',
    'unverified',
  ]
  assert grounded.downgraded == 2 and grounded.dropped == 0


def test_invented_intervention_and_citation_refs_drop_the_item() -> None:
  cited = turn(
    2,
    B,
    citations=(
      Citation(
        document_id='doc', chunk_id='doc:3', filename='p.pdf', excerpt='x'
      ),
    ),
  )
  answer = draft(
    item(['i1']),
    item(['i1', 'inventado']),
    item(['i2'], evidence_ids=['doc:3']),
    item(['i2'], evidence_ids=['doc:99']),
    item(['i1'], evidence_ids=['doc:3']),
  )

  grounded = ground_draft(
    parse_draft(answer),
    range_turns=[turn(1), cited],
    acronyms=ACRONYMS,
    ledger=Ledger(),
  )

  [position] = grounded.positions
  assert [i.intervention_ids for i in position.items] == [('i1',), ('i2',)]
  assert position.items[1].evidence_ids == ('doc:3',)
  assert grounded.dropped == 3


def test_an_unknown_party_drops_its_items() -> None:
  grounded = ground_draft(
    parse_draft(draft(item(['i1']), party='ZZZ')),
    range_turns=transcript(2),
    acronyms=ACRONYMS,
    ledger=Ledger(),
  )

  assert grounded.positions == () and grounded.dropped == 1


@pytest.mark.parametrize(
  ('content', 'cause'),
  [
    ('no es json', 'malformed'),
    ('[1, 2]', 'malformed'),
    (
      '{"positions": [{"party": "AAA", "items": [{"text": 1}]}]}',
      'schema_invalid',
    ),
    (
      '{"agreements": [{"text": "x", "intervention_ids": ["i1"],'
      ' "category": "hecho"}]}',
      'schema_invalid',
    ),
  ],
)
def test_malformed_answers_are_rejected(content: str, cause: str) -> None:
  with pytest.raises(SummaryRejectedError) as raised:
    parse_draft(content)

  assert raised.value.cause == cause


def test_open_questions_link_pending_challenges() -> None:
  challenge = Challenge(
    id=7,
    debate_id='d1',
    source_intervention_id='i2',
    source_agent_id=B,
    target_agent_id=A,
    round_number=1,
  )
  answer = json.dumps(
    {
      'open_questions': [
        {'text': '¿Cómo se financia?', 'intervention_ids': ['i2']}
      ]
    }
  )

  grounded = ground_draft(
    parse_draft(answer),
    range_turns=transcript(2),
    acronyms=ACRONYMS,
    ledger=Ledger(challenges=[challenge]),
  )

  [question] = grounded.open_questions
  assert question.challenge_ids == (7,)


# --- deterministic sections -------------------------------------------


def test_contradictions_corrections_and_topics_come_from_the_rows() -> None:
  rows = [
    *transcript(4),
    turn(
      5,
      'moderator',
      content='Vivienda rural',
      kind=InterventionKind.TOPIC_CHANGE,
    ),
    turn(
      6, 'moderator', content='Sean breves', kind=InterventionKind.MODERATOR
    ),
    turn(7),
  ]
  ledger = Ledger(
    claims=[
      verified(1, VerificationStatus.CONTRADICTED),
      verified(
        2, VerificationStatus.CONTRADICTED, resolution=ClaimResolution.CORRECTED
      ),
      verified(
        3,
        VerificationStatus.CONTRADICTED,
        resolution=ClaimResolution.ACKNOWLEDGED,
      ),
      verified(9, VerificationStatus.CONTRADICTED, intervention='i7'),
    ],
  )
  corrected = ledger.claims[1]
  ledger = Ledger(
    claims=ledger.claims,
    corrections=[
      InterventionCorrection(
        debate_id='d1',
        intervention_id='i4',
        claim_id=corrected.claim.id,
        ref=corrected.ref,
        kind=ClaimResolution.CORRECTED,
      )
    ],
  )

  facts = ground_facts(
    rows, through_sequence=6, initial_topic='Vivienda', ledger=ledger
  )

  assert [c.intervention_id for c in facts.unresolved_contradictions] == [
    'i1',
    'i3',
  ]
  assert [c.resolution for c in facts.unresolved_contradictions] == [
    'open',
    'acknowledged',
  ]
  assert [(c.claim_ref, c.intervention_id) for c in facts.corrections] == [
    (corrected.ref, 'i4')
  ]
  assert [t.topic for t in facts.topic_transitions] == ['Vivienda rural']
  assert facts.current_topic == 'Vivienda rural'
  assert [m.text for m in facts.moderator_instructions] == ['Sean breves']
  assert len(facts.verification_findings) == 3


def test_the_rendered_summary_is_labelled_as_memory_not_evidence() -> None:
  summary = MemorySummary(
    current_topic='Vivienda',
    agreements=(
      SummaryItem(
        text='Ambos piden más vivienda [F1] <b>',
        intervention_ids=('i1', 'i2'),
        category='unverified',
      ),
    ),
  )

  text = render_summary(
    summary,
    RenderContext(sequences={'i1': 1, 'i2': 2}, acronyms=ACRONYMS),
  )

  assert text.startswith(SUMMARY_HEADER)
  assert 'no es evidencia' in text
  assert '[sin verificar] Ambos piden más vivienda' in text
  assert '[#1, #2]' in text
  assert '[F1]' not in text and '<b>' not in text


def test_an_oversized_summary_is_trimmed_once_then_rejected() -> None:
  items = tuple(
    SummaryItem(text='x' * 300, intervention_ids=(f'i{n}',), category='opinion')
    for n in range(1, 9)
  )
  summary = MemorySummary(current_topic='Vivienda', agreements=items)
  render = RenderContext(sequences={}, acronyms=ACRONYMS)

  trimmed, chars, was_trimmed = fit(summary, render, 1200)

  assert was_trimmed and chars <= 1200
  assert len(trimmed.agreements) == 3
  with pytest.raises(SummaryRejectedError) as raised:
    fit(summary, render, 300)
  assert raised.value.cause == 'over_limit'


def test_older_turns_are_those_before_the_recent_window() -> None:
  rows = transcript(6)

  assert [t.id for t in older_turns(rows, rows[-2:])] == [
    'i1',
    'i2',
    'i3',
    'i4',
  ]
  assert older_turns(rows, []) == []


# --- keeper -----------------------------------------------------------


async def store(env: Env, rows: Sequence[Intervention]) -> None:
  await env.create(party_ids=(A, B))
  debates = SqliteDebateRepository(env.conn)
  for row in rows:
    await debates.insert_intervention(row)
  await env.conn.commit()


def keeper(
  env: Env,
  llm: FakeLLM,
  *,
  batch: int = 4,
  max_chars: int = 2000,
  timeout: float = 20.0,
) -> MemoryKeeper:
  return MemoryKeeper(
    debate_id='d1',
    initial_topic='Vivienda',
    acronyms=ACRONYMS,
    repo=SqliteMemorySummaryRepository(env.conn),
    transactions=SqliteUnitOfWork(env.conn),
    llm=llm,
    config=SummaryConfig(
      model='fake/summary',
      batch=batch,
      max_chars=max_chars,
      timeout_seconds=timeout,
    ),
    challenges=SqliteChallengeRepository(env.conn),
  )


def summarizer(mode: SummaryMode = 'valid') -> FakeLLM:
  return FakeLLM(responder=FakeSummaryResponder(mode))


def batch_ids(request: LLMRequest) -> list[str]:
  content = request.messages[-1].content
  return [
    line.split()[1].removeprefix('id=')
    for line in content.splitlines()
    if line.startswith('- id=')
  ]


async def test_nothing_is_summarized_before_the_batch_threshold(
  env: Env,
) -> None:
  rows = transcript(5)
  await store(env, rows)
  llm = summarizer()

  outcome = await keeper(env, llm).update(rows, recent_limit=2, round_number=1)

  assert outcome is None and llm.requests == []


async def test_summaries_are_incremental_and_cached(env: Env) -> None:
  rows = transcript(14)
  await store(env, rows)
  llm = summarizer()
  memory = keeper(env, llm)

  first = await memory.update(rows[:6], recent_limit=2, round_number=1)
  again = await memory.update(rows[:6], recent_limit=2, round_number=1)
  short = await memory.update(rows[:9], recent_limit=2, round_number=1)
  second = await memory.update(rows[:10], recent_limit=2, round_number=1)

  assert first is not None and second is not None
  assert again is None and short is None
  assert first.record.status is SummaryStatus.VALID
  assert first.record.covers_through_sequence == 4
  assert second.record.version == 2
  assert second.record.covers_through_sequence == 8
  first_request, second_request = llm.requests
  assert batch_ids(first_request) == ['i1', 'i2', 'i3', 'i4']
  # Only the new batch is sent, with the previous summary as JSON.
  assert batch_ids(second_request) == ['i5', 'i6', 'i7', 'i8']
  assert '"i1"' in second_request.messages[-1].content
  assert second_request.metadata['agent_id'] == 'summarizer'
  assert second_request.metadata['purpose'] == 'summary'
  assert second_request.model == 'fake/summary'


async def test_recent_turns_stay_in_full_and_the_summary_covers_older(
  env: Env,
) -> None:
  rows = transcript(6)
  await store(env, rows)
  memory = keeper(env, summarizer())
  await memory.update(rows, recent_limit=2, round_number=1)

  digest = await memory.digest(rows, rows[-2:])

  assert digest is not None and digest.summary_version == 1
  assert digest.text.startswith(SUMMARY_HEADER)
  assert '[#1]' in digest.text and '[#4]' in digest.text
  assert '[#5]' not in digest.text
  assert digest.excerpts == 0 and digest.summary_chars <= 2000


@pytest.mark.parametrize('mode', ['malformed', 'empty', 'oversize'])
async def test_a_bad_summary_is_rejected_and_the_last_valid_is_kept(
  env: Env, mode: SummaryMode
) -> None:
  rows = transcript(10)
  await store(env, rows)
  responder = FakeSummaryResponder()
  memory = keeper(env, FakeLLM(responder=responder))
  await memory.update(rows[:6], recent_limit=2, round_number=1)
  responder.mode = mode

  outcome = await memory.update(rows, recent_limit=2, round_number=1)

  assert outcome is not None
  assert outcome.record.status is SummaryStatus.REJECTED
  assert outcome.record.content is None
  assert (
    outcome.record.reason
    == {
      'malformed': 'malformed',
      'empty': 'empty',
      'oversize': 'over_limit',
    }[mode]
  )
  latest = await memory.latest()
  assert latest is not None and latest.version == 1
  digest = await memory.digest(rows, rows[-2:])
  assert digest is not None and digest.summary_version == 1
  # The turns the rejected batch should have covered fall back to
  # bounded transcript excerpts.
  assert digest.excerpts == 4 and '[#5] @AAA' in digest.text


async def test_without_any_valid_summary_excerpts_are_the_fallback(
  env: Env,
) -> None:
  rows = transcript(12)
  await store(env, rows)
  memory = keeper(env, summarizer('malformed'), max_chars=300)
  outcome = await memory.update(rows, recent_limit=2, round_number=1)
  assert outcome is not None and outcome.record.reason == 'malformed'

  digest = await memory.digest(rows, rows[-2:])

  assert digest is not None and digest.summary_version is None
  assert SUMMARY_HEADER not in digest.text
  assert len(digest.text) <= 300
  assert 0 < digest.excerpts < 10 and digest.truncations > 0
  # The most recent older turns are kept.
  assert '[#10]' in digest.text and '[#1]' not in digest.text


async def test_a_rejected_batch_is_not_retried_on_every_turn(env: Env) -> None:
  rows = transcript(12)
  await store(env, rows)
  llm = summarizer('malformed')
  memory = keeper(env, llm)

  await memory.update(rows[:6], recent_limit=2, round_number=1)
  await memory.update(rows[:7], recent_limit=2, round_number=1)
  await memory.update(rows[:10], recent_limit=2, round_number=1)

  assert len(llm.requests) == 2
  # The retry includes the rejected batch again.
  assert batch_ids(llm.requests[1]) == [f'i{n}' for n in range(1, 9)]


async def test_invented_refs_never_survive(
  env: Env,
) -> None:
  rows = transcript(6)
  await store(env, rows)

  invented = await keeper(env, summarizer('invented_ref')).update(
    rows, recent_limit=2, round_number=1
  )
  assert invented is not None and invented.dropped == 1
  content = invented.record.content
  assert content is not None
  ids = {
    i for p in content.positions for x in p.items for i in x.intervention_ids
  }
  assert 'inventado' not in ids


async def test_over_documented_items_are_downgraded(env: Env) -> None:
  rows = transcript(6)
  await store(env, rows)

  outcome = await keeper(env, summarizer('over_documented')).update(
    rows, recent_limit=2, round_number=1
  )

  assert outcome is not None and outcome.downgraded > 0
  content = outcome.record.content
  assert content is not None
  categories = {x.category for p in content.positions for x in p.items}
  assert categories == {'unverified'}


async def test_a_restarted_keeper_loads_the_latest_valid_version(
  env: Env,
) -> None:
  rows = transcript(10)
  await store(env, rows)
  responder = FakeSummaryResponder()
  first = keeper(env, FakeLLM(responder=responder))
  await first.update(rows[:6], recent_limit=2, round_number=1)
  responder.mode = 'malformed'
  await first.update(rows, recent_limit=2, round_number=1)

  llm = summarizer()
  restarted = keeper(env, llm)
  latest = await restarted.latest()
  digest = await restarted.digest(rows, rows[-2:])
  again = await restarted.update(rows, recent_limit=2, round_number=1)

  assert latest is not None and latest.version == 1
  assert digest is not None and digest.summary_version == 1
  # The rejected version 2 counts as the last attempt: nothing is due.
  assert again is None and llm.requests == []
  stored = await SqliteMemorySummaryRepository(env.conn).list_for_debate('d1')
  assert [(r.version, r.status.value) for r in stored] == [
    (1, 'valid'),
    (2, 'rejected'),
  ]


async def test_a_timeout_is_rejected_without_stopping_anything(
  env: Env,
) -> None:
  rows = transcript(6)
  await store(env, rows)
  llm = FakeLLM(responder=FakeSummaryResponder(), delay_for=lambda r: 5.0)

  outcome = await keeper(env, llm, timeout=0.01).update(
    rows, recent_limit=2, round_number=1
  )

  assert outcome is not None
  assert outcome.record.reason == 'llm_failed:timeout'


async def test_a_cancellation_propagates_and_stores_nothing(env: Env) -> None:
  rows = transcript(6)
  await store(env, rows)
  llm = FakeLLM(responder=FakeSummaryResponder(), delay_for=lambda r: 30.0)
  memory = keeper(env, llm)

  task = asyncio.create_task(
    memory.update(rows, recent_limit=2, round_number=1)
  )
  while not llm.requests:
    await asyncio.sleep(0)
  task.cancel()

  with pytest.raises(asyncio.CancelledError):
    await task
  stored = await SqliteMemorySummaryRepository(env.conn).list_for_debate('d1')
  assert stored == []


async def test_a_topic_change_releases_older_turns_into_the_summary(
  env: Env,
) -> None:
  change = turn(
    7, 'moderator', content='Vivienda rural', kind=InterventionKind.TOPIC_CHANGE
  )
  rows = [*transcript(6), change, turn(8), turn(9, B)]
  await store(env, rows)
  llm = summarizer()
  memory = keeper(env, llm)

  outcome = await memory.update(rows, recent_limit=4, round_number=1)

  # After the change the window keeps 2 earlier turns (5, 6) plus 8, 9.
  assert outcome is not None
  assert batch_ids(llm.requests[0]) == ['i1', 'i2', 'i3', 'i4']
  content = outcome.record.content
  assert content is not None and content.current_topic == 'Vivienda rural'
