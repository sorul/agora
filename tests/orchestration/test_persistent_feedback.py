"""Cumulative fact-check feedback and explicit claim corrections over the
real local stack (FakeLLM, the hashing embedder, Qdrant local mode and
SQLite under `tmp_path`)."""

import json
import re
from collections.abc import Callable
from typing import Any

import pytest

from agora.api.queries import load_debate_detail
from agora.api.schemas import DebateDetailOut, InterventionCorrectionOut
from agora.debate.models import DebateStatus
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import (
  RECTIFICATION_SENTENCE,
  SpanishDebateResponder,
)
from agora.llm.ports import LLMRequest, LLMResponse
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.verification_repository import (
  SqliteVerificationRepository,
)
from agora.verification.models import (
  ClaimResolution,
  VerificationStatus,
  VerifiedClaim,
)
from tests.orchestration import test_documentary_debate as documentary
from tests.orchestration.test_documentary_debate import PROGRAM_A, Env
from tests.orchestration.test_round_fact_check import speaker_requests
from tests.orchestration.test_runner import run_until

env = documentary.env

_CLAIM_REF = re.compile(r'<afirmacion ref="(A\d+)"')
_ANY_RAW_MARKER = re.compile(r'\[\s*(RECTIFICO|RECONOZCO)', re.I)
# The structured protocol's sentinel, spelled out so a regression in the
# production constant is caught.
SENTINEL = '\u27e6METADATOS\u27e7'
# Deliberately free of any rectifying lexicon: wording decides nothing.
RECTIFICATION = 'Vuelvo sobre lo que sostuve: el dato aquel no se aguanta.'
_OWN_LINE = re.compile(
  r'^- \[(V-[0-9a-f]+)\] Tu afirmación \(ronda \d+\) — Contradicha', re.M
)
_OTHER_LINE = re.compile(r'^- \[(V-[0-9a-f]+)\] Afirmación de @', re.M)
_INSUFFICIENT_LINE = re.compile(
  r'^- \[(V-[0-9a-f]+)\] Tu afirmación \(ronda \d+\) — Evidencia '
  r'insuficiente: no confirma ni refuta',
  re.M,
)

Marker = Callable[[str], str]


def silent(prompt: str) -> str:
  """Never corrects anything."""
  return ''


def block(refs: list[str], tipo: str = 'rectifica') -> str:
  """The trailing metadata block listing `refs` (empty without refs)."""
  if not refs:
    return ''
  entries = [{'ref': ref, 'tipo': tipo} for ref in refs]
  data = json.dumps({'correcciones': entries}, separators=(',', ':'))
  return f'\n{SENTINEL}{data}'


def rectify(prompt: str) -> str:
  """Rectifies every listed own open contradiction (unusual wording)."""
  refs = _OWN_LINE.findall(prompt)
  return f'{RECTIFICATION}{block(refs)}' if refs else ''


def own_text(debate_output: str) -> str:
  """The fake responder's visible text without its own correction."""
  visible = debate_output.partition(SENTINEL)[0]
  return visible.replace(RECTIFICATION_SENTENCE, '').strip()


class ScriptedLLM(FakeLLM):
  """Claims restate program A; verdicts are `contradicted` in the rounds
  of `contradict`, `insufficient_evidence` in those of `insufficient`, the
  fake fact-checker's otherwise. Debate turns are the
  fake responder's without its own correction, prefixed by the visible
  part of `mark(prompt)` and followed by its metadata block, if any.
  Fact-check calls of the rounds in `failing` fail at the provider."""

  def __init__(
    self,
    *,
    contradict: set[int],
    insufficient: frozenset[int] = frozenset(),
    mark: Marker = silent,
  ) -> None:
    self.failing: set[int] = set()
    debate = SpanishDebateResponder()
    counter = iter(range(10_000))

    def respond(request: LLMRequest) -> str:
      purpose = request.metadata.get('purpose')
      round_number = int(request.metadata.get('round_number', '0'))
      if purpose == 'claim_extraction':
        data = json.loads(debate(request))
        for claim in data['claims']:
          claim.update(
            kind='factual',
            text=f'{PROGRAM_A} ({next(counter)})',
            target_party_id=None,
          )
        return json.dumps(data, ensure_ascii=False)
      if purpose == 'fact_check' and round_number in contradict:
        refs = _CLAIM_REF.findall(request.messages[-1].content)
        return json.dumps(
          {
            'verdicts': [
              {
                'claim_ref': ref,
                'status': 'contradicted',
                'explanation': 'El fragmento [E1] dice lo contrario.',
                'uncertainty': 'low',
                'evidence': [{'marker': 'E1', 'relation': 'contradicts'}],
              }
              for ref in refs
            ]
          }
        )
      if purpose == 'fact_check' and round_number in insufficient:
        refs = _CLAIM_REF.findall(request.messages[-1].content)
        return json.dumps(
          {
            'verdicts': [
              {
                'claim_ref': ref,
                'status': 'insufficient_evidence',
                'explanation': 'Ningún fragmento lo trata.',
                'uncertainty': 'high',
                'evidence': [],
              }
              for ref in refs
            ]
          }
        )
      if purpose in FACT_CHECK_PURPOSES:
        return debate(request)
      text = own_text(debate(request))
      visible, sentinel, data = mark(request.messages[-1].content).partition(
        SENTINEL
      )
      visible = visible.strip()
      out = f'{visible} {text}' if visible else text
      return f'{out}\n{SENTINEL}{data}' if sentinel else out

    super().__init__(responder=respond)

  async def complete(self, request: LLMRequest) -> LLMResponse:
    purpose = request.metadata.get('purpose')
    round_number = int(request.metadata.get('round_number', '0'))
    if purpose in FACT_CHECK_PURPOSES and round_number in self.failing:
      self.requests.append(request)
      raise LLMProviderError('fallo del proveedor', model='x')
    return await super().complete(request)


def corrections_of(
  detail: DebateDetailOut, intervention_id: str
) -> list[InterventionCorrectionOut]:
  [intervention] = [i for i in detail.interventions if i.id == intervention_id]
  return intervention.corrections


def repo(env: Env) -> SqliteVerificationRepository:
  return SqliteVerificationRepository(env.conn)


async def contradicted(env: Env, round_number: int) -> list[VerifiedClaim]:
  claims = await repo(env).list_claims('d1', round_number=round_number)
  found = [c for c in claims if c.contradicted]
  assert found
  return found


def prompts_of(llm: FakeLLM, round_number: int, speaker: str) -> list[str]:
  return [
    r.messages[-1].content
    for r in speaker_requests(llm, round_number)
    if r.metadata['agent_id'] == speaker
  ]


async def test_an_uncorrected_contradiction_stays_in_later_prompts(
  env: Env,
) -> None:
  await env.create()
  llm = ScriptedLLM(contradict={1})

  await env.run(llm, env.provider, rounds=3)

  for item in await contradicted(env, 1):
    speaker = item.claim.speaker_id
    for round_number in (2, 3):
      prompts = prompts_of(llm, round_number, speaker)
      assert prompts
      assert all(item.ref in _OWN_LINE.findall(p) for p in prompts)
    # Silence never resolves.
    assert item.resolution is ClaimResolution.OPEN
  assert env.bus.of_type('claim.resolved') == []


async def test_a_structured_rectification_resolves_the_claim(
  env: Env,
) -> None:
  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=rectify)

  await env.run(llm, env.provider, rounds=3)

  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  by_id = {i.id: i for i in interventions}
  resolved = await contradicted(env, 1)
  events = {e.payload['claim_id']: e for e in env.bus.of_type('claim.resolved')}
  detail = await load_debate_detail(env.conn, 'd1')
  assert detail is not None
  findings = {f.claim_id: f for v in detail.verifications for f in v.findings}
  for item in resolved:
    assert item.resolution is ClaimResolution.CORRECTED
    assert item.resolved_at is not None
    author = by_id[item.resolved_by_intervention_id or '']
    assert author.speaker_id == item.claim.speaker_id
    assert author.round_number == 2
    # The audience sees only the natural-language rectification.
    assert RECTIFICATION in author.content
    assert not _ANY_RAW_MARKER.search(author.content)
    [link] = [
      c
      for c in corrections_of(detail, author.id)
      if c.claim_id == item.claim.id
    ]
    assert (link.ref, link.kind) == (item.ref, 'corrected')
    # Never shown again once corrected.
    # (The rectifying turn itself may still be quoted as history.)
    for prompt in prompts_of(llm, 3, item.claim.speaker_id):
      assert f'- [{item.ref}]' not in prompt
    event = events[item.claim.id]
    assert event.intervention_id == author.id
    assert event.payload == {
      'claim_id': item.claim.id,
      'ref': item.ref,
      'round_number': 1,
      'speaker_id': item.claim.speaker_id,
      'resolution': 'corrected',
      'resolved_by_intervention_id': author.id,
      'resolved_at': event.payload['resolved_at'],
    }
    finding = findings[item.claim.id]
    assert (finding.ref, finding.resolution) == (item.ref, 'corrected')
    assert finding.resolved_by_intervention_id == author.id
    assert finding.resolved_at is not None
  # Each claim is resolved once, after its intervention is announced.
  assert len(events) == len(env.bus.of_type('claim.resolved'))
  # Streamed tokens equal the persisted content: no metadata in either.
  assert_streamed_is_persisted(env, interventions)


def assert_streamed_is_persisted(env: Env, interventions: list[Any]) -> None:
  streamed: dict[str, str] = {}
  for token in env.bus.of_type('intervention.token'):
    key = token.intervention_id or ''
    streamed[key] = streamed.get(key, '') + token.payload['text']
  for intervention in interventions:
    assert streamed[intervention.id] == intervention.content
    assert not _ANY_RAW_MARKER.search(intervention.content)
    assert SENTINEL not in intervention.content
    assert 'correcciones' not in intervention.content
    assert '\u27e6' not in intervention.content


async def test_an_acknowledgement_keeps_the_claim_visible(env: Env) -> None:
  def acknowledge(prompt: str) -> str:
    refs = [f'v-{r[2:].upper()}' for r in _OWN_LINE.findall(prompt)]
    return f'Tomo nota de ese reparo.{block(refs, "reconoce")}' if refs else ''

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=acknowledge)

  await env.run(llm, env.provider, rounds=3)

  for item in await contradicted(env, 1):
    assert item.resolution is ClaimResolution.ACKNOWLEDGED
    prompts = prompts_of(llm, 3, item.claim.speaker_id)
    assert prompts
    line = f'- [{item.ref}] Tu afirmación (ronda 1) — Contradicha, reconocida'
    assert all(line in p for p in prompts)
  payloads = [e.payload for e in env.bus.of_type('claim.resolved')]
  assert payloads and {p['resolution'] for p in payloads} == {'acknowledged'}


async def test_every_recorded_correction_is_announced(env: Env) -> None:
  """A repeated acknowledgement does not move the claim (no
  `claim.resolved`) but its row is still announced live."""

  def acknowledge(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    return f'Tomo nota de ese reparo.{block(refs, "reconoce")}' if refs else ''

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=acknowledge)

  await env.run(llm, env.provider, rounds=3)

  rows = await repo(env).list_corrections('d1')
  recorded = env.bus.of_type('correction.recorded')
  assert [(e.intervention_id, e.payload) for e in recorded] == [
    (
      r.intervention_id,
      {
        'intervention_id': r.intervention_id,
        'claim_id': r.claim_id,
        'ref': r.ref,
        'kind': 'acknowledged',
      },
    )
    for r in rows
  ]
  resolving = {
    e.payload['resolved_by_intervention_id']
    for e in env.bus.of_type('claim.resolved')
  }
  # Some rows belong to interventions whose acknowledgement moved nothing.
  repeated = {r.intervention_id for r in rows} - resolving
  assert repeated
  # Each announcement follows its intervention's `intervention.completed`
  # (and its `claim.resolved`, if any).
  seq = {e.seq: e for e in env.bus.events}
  for event in recorded:
    before = [e for s_, e in seq.items() if s_ < event.seq]
    assert any(
      e.type == 'intervention.completed'
      and e.intervention_id == event.intervention_id
      for e in before
    )


async def test_entries_for_others_or_unknown_claims_are_ignored(
  env: Env,
) -> None:
  def hijack(prompt: str) -> str:
    refs = [*_OTHER_LINE.findall(prompt), 'V-000000']
    return f'{RECTIFICATION}{block(refs)}'

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=hijack)

  await env.run(llm, env.provider, rounds=2)

  assert any(
    _OTHER_LINE.search(p)
    for r in speaker_requests(llm, 2)
    for p in [r.messages[-1].content]
  )
  for item in await contradicted(env, 1):
    assert item.resolution is ClaimResolution.OPEN
  assert env.bus.of_type('claim.resolved') == []


async def test_insufficient_evidence_is_never_a_resolvable_contradiction(
  env: Env,
) -> None:
  def rectify_all(prompt: str) -> str:
    refs = _INSUFFICIENT_LINE.findall(prompt)
    return f'{RECTIFICATION}{block(refs)}' if refs else ''

  await env.create()
  llm = ScriptedLLM(
    contradict=set(), insufficient=frozenset({1}), mark=rectify_all
  )

  await env.run(llm, env.provider, rounds=2)

  claims = await repo(env).list_claims('d1', round_number=1)
  insufficient = [
    c
    for c in claims
    if c.verdict is not None
    and c.verdict.status is VerificationStatus.INSUFFICIENT_EVIDENCE
  ]
  assert insufficient
  prompts = [r.messages[-1].content for r in speaker_requests(llm, 2)]
  assert any(_INSUFFICIENT_LINE.search(p) for p in prompts)
  assert not any('Contradicha' in p for p in prompts)
  assert all(c.resolution is ClaimResolution.OPEN for c in claims)
  assert env.bus.of_type('claim.resolved') == []


async def test_a_legacy_inline_marker_resolves_nothing(env: Env) -> None:
  """Even backed by explicit wording, an inline marker in new output is
  only removed from the text: it no longer resolves anything."""

  def legacy(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    return ' '.join(
      f'[RECTIFICO {ref}] Rectifico mi afirmación anterior.' for ref in refs
    )

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=legacy)

  await env.run(llm, env.provider, rounds=3)

  assert env.bus.of_type('claim.resolved') == []
  detail = await load_debate_detail(env.conn, 'd1')
  assert detail is not None
  assert all(i.corrections == [] for i in detail.interventions)
  for item in await contradicted(env, 1):
    assert item.resolution is ClaimResolution.OPEN
    # Still listed as an unresolved own contradiction afterwards.
    prompts = prompts_of(llm, 3, item.claim.speaker_id)
    assert prompts
    assert all(item.ref in _OWN_LINE.findall(p) for p in prompts)
  for intervention in await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  ):
    assert not _ANY_RAW_MARKER.search(intervention.content)


async def test_feedback_survives_a_restart_through_a_retry(env: Env) -> None:
  await env.create()
  llm = ScriptedLLM(contradict={1})
  llm.failing = {2}
  first = env.runner(llm, env.provider)
  await first.start('d1')
  await run_until(env, first, rounds=3)
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.AWAITING_VERIFICATION

  # A new runner (as after a restart) with a fresh client continues.
  fresh = ScriptedLLM(contradict={1})
  second = env.runner(fresh, env.provider)
  await second.retry_verification('d1')
  await run_until(env, second, rounds=3)

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.STOPPED
  for item in await contradicted(env, 1):
    prompts = prompts_of(fresh, 3, item.claim.speaker_id)
    assert prompts
    assert all(item.ref in _OWN_LINE.findall(p) for p in prompts)


@pytest.mark.parametrize(
  'tail',
  [
    '{"correcciones":[{"ref":"REF","tipo":"rectifica"}',  # truncated
    '{correcciones: [REF]}',  # not JSON
    '{"correcciones":[{"ref":"REF","tipo":"rectifica"}],"x":1}',  # schema
    '{"correcciones":[{"ref":"REF","tipo":"retira"}]}',  # unknown kind
  ],
)
async def test_an_invalid_block_resolves_nothing_and_keeps_the_text(
  env: Env, tail: str
) -> None:
  def broken(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    if not refs:
      return ''
    return f'{RECTIFICATION}\n{SENTINEL}{tail.replace("REF", refs[0])}'

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=broken)

  interventions = await env.run(llm, env.provider, rounds=2)

  assert env.bus.of_type('claim.resolved') == []
  assert await repo(env).list_corrections('d1') == []
  for item in await contradicted(env, 1):
    assert item.resolution is ClaimResolution.OPEN
  corrected_turns = [i for i in interventions if RECTIFICATION in i.content]
  assert corrected_turns
  assert all(i.round_number == 2 for i in corrected_turns)
  assert_streamed_is_persisted(env, interventions)


async def test_duplicate_entries_resolve_a_claim_once(env: Env) -> None:
  def twice(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    return f'{RECTIFICATION}{block(refs * 2)}' if refs else ''

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=twice)

  await env.run(llm, env.provider, rounds=2)

  resolved = await contradicted(env, 1)
  assert all(c.resolution is ClaimResolution.CORRECTED for c in resolved)
  events = [e.payload['claim_id'] for e in env.bus.of_type('claim.resolved')]
  assert sorted(events) == sorted(c.claim.id for c in resolved)
  rows = await repo(env).list_corrections('d1')
  pairs = [(r.intervention_id, r.claim_id) for r in rows]
  assert len(pairs) == len(set(pairs))


async def test_the_block_is_read_after_the_visible_word_limit(
  env: Env,
) -> None:
  long_text = ' '.join(['palabra'] * 40)

  def verbose(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    return f'{long_text}{block(refs)}' if refs else ''

  await env.create(max_words_per_intervention=20)
  llm = ScriptedLLM(contradict={1}, mark=verbose)

  interventions = await env.run(llm, env.provider, rounds=2)

  resolved = await contradicted(env, 1)
  assert all(c.resolution is ClaimResolution.CORRECTED for c in resolved)
  by_id = {i.id: i for i in interventions}
  for item in resolved:
    author = by_id[item.resolved_by_intervention_id or '']
    assert author.truncated is True
    assert author.content == ' '.join(['palabra'] * 20)
  assert_streamed_is_persisted(env, interventions)


async def test_corrections_survive_a_restart_through_a_retry(env: Env) -> None:
  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=rectify)
  llm.failing = {2}
  first = env.runner(llm, env.provider)
  await first.start('d1')
  await run_until(env, first, rounds=3)
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.AWAITING_VERIFICATION
  rows_before = await repo(env).list_corrections('d1')
  assert rows_before

  # A new runner (as after a restart) with a fresh, silent client.
  fresh = ScriptedLLM(contradict={1})
  second = env.runner(fresh, env.provider)
  await second.retry_verification('d1')
  await run_until(env, second, rounds=3)

  assert await repo(env).list_corrections('d1') == rows_before
  for item in await contradicted(env, 1):
    assert item.resolution is ClaimResolution.CORRECTED
    for prompt in prompts_of(fresh, 3, item.claim.speaker_id):
      assert f'- [{item.ref}]' not in prompt


def max_tokens_of(llm: FakeLLM, round_number: int) -> dict[str, list[int]]:
  found: dict[str, list[int]] = {}
  for r in speaker_requests(llm, round_number):
    assert r.max_tokens is not None
    found.setdefault(r.metadata['agent_id'], []).append(r.max_tokens)
  return found


async def test_the_token_allowance_covers_only_correctable_claims(
  env: Env,
) -> None:
  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=rectify)

  await env.run(llm, env.provider, rounds=3)

  resolved = await contradicted(env, 1)
  assert all(c.resolution is ClaimResolution.CORRECTED for c in resolved)
  # Round 1 has no feedback: the plain word-limit budget.
  [plain] = {t for ts in max_tokens_of(llm, 1).values() for t in ts}
  speakers = {c.claim.speaker_id for c in resolved}
  second = max_tokens_of(llm, 2)
  # The first round-2 turn sees its own claims still open: room for the
  # metadata block. Once it rectified them, later turns get none.
  for speaker in speakers:
    first, *later = second[speaker]
    assert first > plain
    assert later == [plain] * len(later)
  # Round 3: the claims are corrected (final), nothing is correctable.
  assert {t for ts in max_tokens_of(llm, 3).values() for t in ts} == {plain}


async def test_an_overflowing_block_ends_the_turn_without_corrections(
  env: Env,
) -> None:
  def overflowing(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    if not refs:
      return ''
    # Valid JSON padded past the block size limit.
    return f'{RECTIFICATION}{block(refs)}' + ' ' * 3000 + '\n'

  await env.create()
  llm = ScriptedLLM(contradict={1}, mark=overflowing)

  interventions = await env.run(llm, env.provider, rounds=2)

  for item in await contradicted(env, 1):
    assert item.resolution is ClaimResolution.OPEN
  assert await repo(env).list_corrections('d1') == []
  assert env.bus.of_type('claim.resolved') == []
  assert env.bus.of_type('correction.recorded') == []
  rectifying = [i for i in interventions if RECTIFICATION in i.content]
  assert rectifying
  for intervention in rectifying:
    assert SENTINEL not in intervention.content
    assert 'correcciones' not in intervention.content
  assert_streamed_is_persisted(env, interventions)
