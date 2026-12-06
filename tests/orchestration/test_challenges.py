"""Direct challenges on debate runs (FakeLLM, SQLite under `tmp_path`):
classified from `@ACRONYM` mentions, stored with their turn, prioritized
by the coordinator, resolved, expired or dropped, and kept across pauses
and restarts."""

from collections import Counter
from collections.abc import Callable
from itertools import pairwise
from typing import Any

from agora.api.queries import load_challenges
from agora.debate.challenges import Challenge, ChallengeStatus
from agora.debate.models import (
  DebateStatus,
  InterventionKind,
  RoundStatus,
)
from agora.debate.moderation import parse_topic_change
from agora.llm import catalog
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest
from agora.orchestration import runner as runner_module
from agora.orchestration.challenges import resolution
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.persistence.sqlite.transaction import transaction
from agora.personas.seed import load_personas
from tests.orchestration import test_runner
from tests.orchestration.test_directed_questions import paused_at
from tests.orchestration.test_moderation import prompt, started, stored, turns
from tests.orchestration.test_pause_resume import start_and_pause_mid_stream
from tests.orchestration.test_runner import PARTY_IDS, Env, run_until

env = test_runner.env

ACRONYMS = {p.party.id: p.party.acronym for p in load_personas()}
A, B, C = PARTY_IDS[:3]
Script = Callable[[str, int], str]


def scripted(
  script: Script, prompts: list[str] | None = None, *, delay: float = 0.0
) -> FakeLLM:
  """Debate turns from `script(acronym, call_number)`; everything else
  (fact checking) from the regular fake responder."""
  base = SpanishDebateResponder()
  calls: Counter[str] = Counter()

  def respond(request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'intervention':
      return base(request)
    acronym = request.metadata['agent_acronym']
    calls[acronym] += 1
    if prompts is not None:
      prompts.append(f'{acronym}\n{prompt(request)}')
    return script(acronym, calls[acronym])

  return FakeLLM(responder=respond, chunk_delay_seconds=delay)


def at(party_id: str) -> str:
  return f'@{ACRONYMS[party_id]}'


async def challenges(env: Env) -> list[Challenge]:
  return await SqliteChallengeRepository(env.conn).list_for_debate('d1')


def events(env: Env, type: Any) -> list[dict[str, Any]]:
  return [e.payload for e in env.bus.of_type(type)]


async def test_a_direct_challenge_is_stored_and_answered_next(
  env: Env,
) -> None:
  await env.create(
    parallel_openings=False,
    party_ids=(A, B, C),
  )
  prompts: list[str] = []

  def script(acronym: str, call: int) -> str:
    if acronym == ACRONYMS[A] and call == 1:
      return f'Discrepo de {at(C)} en todo. Sus cuentas no cuadran.'
    return 'Mantengo mi postura con argumentos [hipotético].'

  runner = env.runner(scripted(script, prompts))
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  rows = turns(await stored(env))
  assert [r.speaker_id for r in rows[:2]] == [A, C]
  [row] = await challenges(env)
  assert (row.source_agent_id, row.target_agent_id) == (A, C)
  assert row.kind == 'challenge' and row.round_number == 1
  assert row.source_intervention_id == rows[0].id
  assert row.target_intervention_id is None  # C had not spoken yet.
  assert row.status is ChallengeStatus.ANSWERED
  assert row.resolved_by_intervention_id == rows[1].id
  assert row.resolved_round == 1
  second = started(env)[1]
  assert (second['reason'], second['addressed_by']) == ('pending_reply', A)
  c_prompt = next(p for p in prompts if p.startswith(ACRONYMS[C]))
  assert 'Interpelaciones pendientes dirigidas a ti' in c_prompt
  assert f'{at(A)} (réplica' in c_prompt
  created = events(env, 'challenge.created')
  resolved = events(env, 'challenge.resolved')
  assert [(e['id'], e['kind'], e['status']) for e in created] == [
    (row.id, 'challenge', 'pending')
  ]
  assert [(e['id'], e['status']) for e in resolved] == [(row.id, 'answered')]
  completed = events(env, 'intervention.completed')
  assert completed[0]['challenges'] == [
    {'id': row.id, 'target_agent_id': C, 'kind': 'challenge'}
  ]
  trace = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  kinds = [e.payload.get('event') for e in trace if e.kind == 'challenge']
  assert kinds == ['created', 'resolved']
  selected = [e for e in trace if e.kind == 'speaker_selected']
  assert selected[1].payload['pending_challenges'] == {'challenge': 1}
  listed = await load_challenges(env.conn, 'd1')
  assert [(c.id, c.status, c.kind) for c in listed] == [
    (row.id, 'answered', 'challenge')
  ]


async def test_a_challenge_links_the_targets_latest_turn(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    party_ids=(A, B, C),
  )

  def script(acronym: str, call: int) -> str:
    if acronym == ACRONYMS[C]:
      return f'¿De dónde saca esa cifra {at(B)}?'
    return 'Expongo mi postura [hipotético].'

  runner = env.runner(scripted(script))
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  rows = turns(await stored(env))
  [row] = await challenges(env)
  assert row.kind == 'question'
  assert row.target_intervention_id == next(
    r.id for r in rows if r.speaker_id == B
  )
  # No turn limit: the challenged party answers within the round.
  assert row.status is ChallengeStatus.ANSWERED
  assert row.resolved_round == 1
  [resolved] = events(env, 'challenge.resolved')
  assert (resolved['id'], resolved['status']) == (row.id, 'answered')


async def test_invalid_targets_are_ignored_and_traced(env: Env) -> None:
  await env.create(party_ids=(A, B))

  def script(acronym: str, call: int) -> str:
    return f'Hablo yo, @{acronym}, y no @ZZZ.'

  runner = env.runner(scripted(script))
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  assert await challenges(env) == []
  trace = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  invalid = [e.payload for e in trace if e.kind == 'challenge']
  assert {(p['event'], p['acronym'], p['reason']) for p in invalid} == {
    ('invalid_target', ACRONYMS[A], 'self'),
    ('invalid_target', ACRONYMS[B], 'self'),
    ('invalid_target', 'ZZZ', 'unknown'),
  }


async def test_a_reply_request_gives_the_floor_once(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    party_ids=(A, B, C),
  )

  def script(acronym: str, call: int) -> str:
    if acronym == ACRONYMS[A] and call == 1:
      return f'{at(B)} se equivoca de plano.'
    if acronym == ACRONYMS[B]:
      return f'Respondo. Solicito réplica a {at(A)}.'
    return 'Sigo con mi argumento [hipotético].'

  runner = env.runner(scripted(script))
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  reasons = [(p['party_id'], p['reason']) for p in started(env)]
  assert reasons.count((B, 'reply_request')) == 1
  requests = [c for c in await challenges(env) if c.kind == 'reply_request']
  assert len(requests) >= 2  # B asked in every turn …
  # … but each request was consumed by B's next turn.
  assert all(c.status is ChallengeStatus.ANSWERED for c in requests[:-1]), (
    requests
  )


async def test_a_circular_exchange_is_capped(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    party_ids=(A, B, C),
  )
  other = {ACRONYMS[A]: B, ACRONYMS[B]: A}

  def script(acronym: str, call: int) -> str:
    if acronym in other:
      return f'{at(other[acronym])} vuelve a equivocarse.'
    return 'Propongo otra cosa [hipotético].'

  runner = env.runner(scripted(script))
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  sequence = [(p['party_id'], p['reason']) for p in started(env)]
  streak = longest = 0
  for (prev, _), (party, reason) in pairwise(sequence):
    pair = {prev, party} == {A, B}
    streak = streak + 1 if pair and reason == 'pending_reply' else 0
    longest = max(longest, streak)
  assert longest == 2, sequence
  assert C in [party for party, _ in sequence[:4]]


async def test_a_pending_challenge_survives_a_pause(env: Env) -> None:
  await env.create(
    parallel_openings=False,
    party_ids=(A, B, C),
  )

  def script(acronym: str, call: int) -> str:
    if acronym == ACRONYMS[A]:
      return f'{at(C)} no dice la verdad. ' + 'Palabra ' * 30
    return 'Respondo con calma. ' + 'Palabra ' * 30

  runner = env.runner(scripted(script, delay=0.01))
  await start_and_pause_mid_stream(env, runner, completed=1)
  [pending] = await challenges(env)
  assert pending.status is ChallengeStatus.PENDING

  await runner.resume('d1')
  await run_until(env, runner, rounds=1)

  rows = turns(await stored(env))
  assert [r.speaker_id for r in rows[:2]] == [A, C]
  [row] = await challenges(env)
  assert row.status is ChallengeStatus.ANSWERED
  assert row.resolved_by_intervention_id == rows[1].id


async def seed_challenge(
  env: Env, source: str, target: str, round_number: int, source_id: str
) -> Challenge:
  repo = SqliteChallengeRepository(env.conn)
  async with transaction(env.conn):
    return await repo.insert(
      Challenge(
        debate_id='d1',
        source_intervention_id=source_id,
        source_agent_id=source,
        target_agent_id=target,
        round_number=round_number,
      )
    )


async def test_a_restarted_run_rebuilds_challenges_from_storage(
  env: Env,
) -> None:
  # Two parties, round 2 paused after A spoke (a run that crashed or was
  # paused): the challenge A made there lives only in the table.
  await paused_at(env, (A,), number=2)
  seeded = await seed_challenge(env, A, B, 2, 'seed3')
  runner = env.runner(scripted(lambda acronym, call: 'Respondo [hipotético].'))

  await runner.resume('d1')
  await run_until(env, runner, rounds=2)

  first = started(env)[0]
  assert (first['party_id'], first['reason']) == (B, 'pending_reply')
  [row] = await challenges(env)
  assert row.id == seeded.id and row.status is ChallengeStatus.ANSWERED


async def test_unanswered_challenges_expire(env: Env) -> None:
  await paused_at(env, (A, B), number=2, round_status=RoundStatus.COMPLETED)
  old = await seed_challenge(env, A, B, 1, 'seed1')
  recent = await seed_challenge(env, B, A, 2, 'seed4')
  runner = env.runner(scripted(lambda acronym, call: 'Sigo [hipotético].'))

  await runner.resume('d1')
  await run_until(env, runner, rounds=3)

  rows = {c.id: c for c in await challenges(env)}
  assert rows[old.id].status is ChallengeStatus.EXPIRED
  assert (rows[old.id].reason, rows[old.id].resolved_round) == ('no_reply', 3)
  assert rows[recent.id].status is ChallengeStatus.ANSWERED
  resolved = events(env, 'challenge.resolved')
  assert (old.id, 'expired') in [(e['id'], e['status']) for e in resolved]


async def test_a_topic_change_drops_pending_challenges(env: Env) -> None:
  await paused_at(env, (A,), number=1)
  seeded = await seed_challenge(env, A, B, 1, 'seed1')
  runner = env.runner(scripted(lambda acronym, call: 'Sigo [hipotético].'))

  row = await runner.moderate('d1', parse_topic_change({'topic': '¿Paro?'}))

  assert row.kind is InterventionKind.TOPIC_CHANGE
  [dropped] = await challenges(env)
  assert dropped.id == seeded.id
  assert dropped.status is ChallengeStatus.DROPPED
  assert dropped.reason == 'topic_changed'
  assert [
    (e['id'], e['status'], e['reason'])
    for e in events(env, 'challenge.resolved')
  ] == [(seeded.id, 'dropped', 'topic_changed')]
  assert (await env.debate()).status is DebateStatus.PAUSED


async def test_the_fact_checker_model_is_resolved_by_role(
  env: Env, monkeypatch: Any
) -> None:
  await env.create(party_ids=(A, B))
  calls: list[tuple[str, str]] = []

  def spy(role: Any, debate_model: str, settings: Any) -> Any:
    calls.append((role, debate_model))
    return catalog.resolve_role_model(role, debate_model, settings)

  monkeypatch.setattr(runner_module, 'resolve_role_model', spy)
  runner = env.runner(scripted(lambda acronym, call: 'Hola [hipotético].'))
  await runner.start('d1')
  await run_until(env, runner, rounds=1)

  assert ('fact_check', env.settings.default_model) in calls


def owed(source: str, target: str, challenge_id: int) -> Challenge:
  return Challenge(
    id=challenge_id,
    debate_id='d1',
    source_intervention_id=f'turn-{challenge_id}',
    source_agent_id=source,
    target_agent_id=target,
    round_number=1,
  )


def test_one_reply_answers_every_challenge_of_the_same_source() -> None:
  # Brief §11: two challenges of one party, answered by one turn.
  pending = [owed(A, B, 1), owed(A, B, 2)]

  assert resolution(pending, B).ids == (1, 2)


def test_a_reply_never_answers_an_unmentioned_other_source() -> None:
  # B owes A first (oldest) and C later: a reply that mentions only A
  # leaves C's challenge pending; mentioning C answers it too.
  pending = [owed(A, B, 1), owed(C, B, 2)]

  assert resolution(pending, B, (A,)).ids == (1,)
  assert resolution(pending, B).ids == (1,)
  assert resolution(pending, B, (A, C)).ids == (1, 2)
  # Challenges addressed to another party are never answered by B.
  assert resolution([owed(A, C, 3)], B, (A,)).ids == ()
