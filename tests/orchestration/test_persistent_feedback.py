"""Cumulative fact-check feedback and explicit claim corrections over the
real local stack (FakeLLM, the hashing embedder, Qdrant local mode and
SQLite under `tmp_path`)."""

import json
import re
from collections.abc import Callable

from agora.api.queries import load_debate_detail
from agora.api.schemas import DebateDetailOut, InterventionCorrectionOut
from agora.debate.models import DebateStatus
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import SpanishDebateResponder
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

env = documentary.env

_CLAIM_REF = re.compile(r'<afirmacion ref="(A\d+)"')
_ANY_MARKER = re.compile(r'\[RECTIFICO V-[0-9a-f]+\]\s*')
_ANY_RAW_MARKER = re.compile(r'\[\s*(RECTIFICO|RECONOZCO)', re.I)
RECTIFICATION = 'Rectifico mi afirmación anterior: no la mantengo.'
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
  """Never writes a correction marker."""
  return ''


class ScriptedLLM(FakeLLM):
  """Claims restate program A; verdicts are `contradicted` in the rounds
  of `contradict`, `insufficient_evidence` in those of `insufficient`, the
  fake fact-checker's otherwise. Debate turns are the
  fake responder's without its own markers, prefixed by `mark(prompt)`.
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
      text = _ANY_MARKER.sub('', debate(request))
      prefix = mark(request.messages[-1].content)
      return f'{prefix} {text}' if prefix else text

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
  await env.create(rounds=3)
  llm = ScriptedLLM(contradict={1})

  await env.run(llm, env.provider)

  for item in await contradicted(env, 1):
    speaker = item.claim.speaker_id
    for round_number in (2, 3):
      prompts = prompts_of(llm, round_number, speaker)
      assert prompts
      assert all(item.ref in _OWN_LINE.findall(p) for p in prompts)
    # Silence never resolves.
    assert item.resolution is ClaimResolution.OPEN
  assert env.bus.of_type('claim.resolved') == []


async def test_an_explicit_rectification_resolves_the_claim(env: Env) -> None:
  def rectify(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    return ' '.join(f'[RECTIFICO {ref}] {RECTIFICATION}' for ref in refs)

  await env.create(rounds=3)
  llm = ScriptedLLM(contradict={1}, mark=rectify)

  await env.run(llm, env.provider)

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
  # Streamed tokens equal the persisted content: no marker in either.
  streamed: dict[str, str] = {}
  for token in env.bus.of_type('intervention.token'):
    key = token.intervention_id or ''
    streamed[key] = streamed.get(key, '') + token.payload['text']
  for intervention in interventions:
    assert streamed[intervention.id] == intervention.content
    assert not _ANY_RAW_MARKER.search(intervention.content)


async def test_an_acknowledgement_keeps_the_claim_visible(env: Env) -> None:
  def acknowledge(prompt: str) -> str:
    return ' '.join(
      f'[ reconozco  v-{r[2:]} ] Reconozco que la verificación me contradice.'
      for r in _OWN_LINE.findall(prompt)
    )

  await env.create(rounds=3)
  llm = ScriptedLLM(contradict={1}, mark=acknowledge)

  await env.run(llm, env.provider)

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
    return ' '.join(
      f'[RECONOZCO {r}] Reconozco que la verificación me contradice.'
      for r in _OWN_LINE.findall(prompt)
    )

  await env.create(rounds=3)
  llm = ScriptedLLM(contradict={1}, mark=acknowledge)

  await env.run(llm, env.provider)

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


async def test_markers_for_others_or_unknown_claims_are_ignored(
  env: Env,
) -> None:
  def hijack(prompt: str) -> str:
    refs = [*_OTHER_LINE.findall(prompt), 'V-000000']
    return ' '.join(f'[RECTIFICO {ref}] {RECTIFICATION}' for ref in refs)

  await env.create(rounds=2)
  llm = ScriptedLLM(contradict={1}, mark=hijack)

  await env.run(llm, env.provider)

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
    return ' '.join(f'[RECTIFICO {ref}] {RECTIFICATION}' for ref in refs)

  await env.create(rounds=2)
  llm = ScriptedLLM(
    contradict=set(), insufficient=frozenset({1}), mark=rectify_all
  )

  await env.run(llm, env.provider)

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


async def test_a_marker_without_rectification_wording_resolves_nothing(
  env: Env,
) -> None:
  def bare(prompt: str) -> str:
    refs = _OWN_LINE.findall(prompt)
    return ' '.join(f'[RECTIFICO {ref}] Las cifras son otras.' for ref in refs)

  await env.create(rounds=3)
  llm = ScriptedLLM(contradict={1}, mark=bare)

  await env.run(llm, env.provider)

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
  await env.create(rounds=3)
  llm = ScriptedLLM(contradict={1})
  llm.failing = {2}
  first = env.runner(llm, env.provider)
  await first.start('d1')
  await first.wait('d1')
  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.AWAITING_VERIFICATION

  # A new runner (as after a restart) with a fresh client continues.
  fresh = ScriptedLLM(contradict={1})
  second = env.runner(fresh, env.provider)
  await second.retry_verification('d1')
  await second.wait('d1')

  debate = await SqliteDebateRepository(env.conn).get('d1')
  assert debate is not None
  assert debate.status is DebateStatus.FINISHED
  for item in await contradicted(env, 1):
    prompts = prompts_of(fresh, 3, item.claim.speaker_id)
    assert prompts
    assert all(item.ref in _OWN_LINE.findall(p) for p in prompts)
