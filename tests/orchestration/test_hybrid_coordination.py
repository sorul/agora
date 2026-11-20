"""Hybrid coordination on debate runs (FakeLLM, SQLite under `tmp_path`):
the coordinator model is asked only on real balance ties, its choice is
validated, metered under `coordinator` and traced, and any problem keeps
the deterministic choice."""

import dataclasses
import json
import re
from typing import Any

from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest
from agora.observability.trace import TraceEvent
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from tests.orchestration import test_runner
from tests.orchestration.test_runner import PARTY_IDS, Env

env = test_runner.env

A, B, C = PARTY_IDS[:3]
_LISTED = re.compile(r'^Elige exactamente uno de: (.+)\.$', re.M)


def last_candidate_llm() -> FakeLLM:
  """The regular fake, but the coordinator picks the last candidate
  listed (never the deterministic choice, which is listed first)."""
  base = SpanishDebateResponder()

  def respond(request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'coordination':
      return base(request)
    found = _LISTED.search(request.messages[-1].content)
    assert found is not None
    last = found.group(1).split(', ')[-1]
    return json.dumps({'speaker': last, 'reason': 'Réplica pertinente.'})

  return FakeLLM(responder=respond)


def coordination_requests(llm: FakeLLM) -> list[LLMRequest]:
  return [r for r in llm.requests if r.metadata['purpose'] == 'coordination']


def tie_of(traced: list[TraceEvent]) -> TraceEvent:
  [tie] = [e for e in traced if e.payload['ambiguity'] is not None]
  assert tie.payload['rule'] == 'balance' and tie.round_number == 2
  return tie


async def decisions(env: Env) -> list[TraceEvent]:
  traces = SqliteTraceRepository(env.conn)
  return await traces.list_coordinator_decisions('d1')


def with_settings(env: Env, **update: Any) -> Env:
  return dataclasses.replace(
    env, settings=env.settings.model_copy(update=update)
  )


async def run(env: Env, llm: FakeLLM) -> None:
  # Four parties, four turns a round: in round 2 a challenge is answered
  # and then two parties tie, so the tie carries a value signal
  # (`answered_challenge`); "a party already spoke" alone is none.
  await env.create(
    rounds=2,
    max_interventions_per_round=4,
    party_ids=PARTY_IDS,
    parallel_openings=False,
  )
  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')


async def test_a_real_tie_asks_the_coordinator_model(env: Env) -> None:
  llm = last_candidate_llm()

  await run(env, llm)

  traced = await decisions(env)
  tie = tie_of(traced)
  # Only balance decisions on a real tie carry an ambiguity.
  for event in traced:
    if event is not tie:
      assert event.payload['ambiguity'] is None
      assert not event.payload['llm_called']
  ambiguity = tie.payload['ambiguity']
  assert ambiguity['signals'] == ['answered_challenge']
  assert len(ambiguity['candidates']) == 2
  assert tie.payload['reason'] == 'balance_llm'
  assert tie.payload['llm_used'] and tie.payload['llm_called']
  assert tie.payload['note'] == 'Réplica pertinente.'
  assert tie.agent_id == ambiguity['candidates'][-1] != ambiguity['fallback']
  assert tie.payload['deferred'] == [
    'moderator_priority',
    'pending_reply',
    'reply_request',
    'opening',
  ]
  assert set(tie.payload['eligible']) == set(PARTY_IDS)
  [request] = coordination_requests(llm)
  assert request.metadata['agent_id'] == 'coordinator'
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  [cost] = [c for c in costs if c.agent_id == 'coordinator']
  assert cost.purpose == 'coordination'
  assert cost.call_id == tie.payload['llm_call_id']
  assert cost.round_number == 2
  started = [e.payload for e in env.bus.of_type('intervention.started')]
  [chosen] = [p for p in started if p['reason'] == 'balance_llm']
  assert chosen['party_id'] == tie.agent_id
  assert chosen['selection_note'] == 'Réplica pertinente.'
  assert all('selection_note' not in p for p in started if p is not chosen)


async def test_an_invalid_choice_keeps_the_deterministic_speaker(
  env: Env,
) -> None:
  responder = SpanishDebateResponder()
  responder.coordinator.mode = 'invalid_speaker'
  llm = FakeLLM(responder=responder)

  await run(env, llm)

  tie = tie_of(await decisions(env))
  assert tie.payload['reason'] == 'balance'
  assert tie.agent_id == tie.payload['ambiguity']['fallback']
  assert tie.payload['fallback_reason'] == 'llm_rejected:unknown_speaker'
  assert tie.payload['llm_rejected'] == {
    'speaker': 'ZZZ',
    'cause': 'unknown_speaker',
  }
  assert tie.payload['llm_called'] and not tie.payload['llm_used']
  assert len(coordination_requests(llm)) == 1


async def test_disabled_coordination_makes_no_call(env: Env) -> None:
  llm = test_runner.fake_llm()

  await run(with_settings(env, hybrid_coordination_enabled=False), llm)

  assert coordination_requests(llm) == []
  tie = tie_of(await decisions(env))
  assert tie.payload['ambiguity'] is not None
  assert tie.payload['fallback_reason'] == 'llm_skipped:disabled'
  costs = await SqliteCostRepository(env.conn).list_for_debate('d1')
  assert all(c.agent_id != 'coordinator' for c in costs)


async def test_the_per_round_call_cap_is_enforced(env: Env) -> None:
  llm = test_runner.fake_llm()

  await run(with_settings(env, coordinator_max_calls_per_round=0), llm)

  assert coordination_requests(llm) == []
  tie = tie_of(await decisions(env))
  assert tie.payload['fallback_reason'] == 'llm_skipped:call_cap'


async def test_the_default_fake_debate_still_finishes(env: Env) -> None:
  llm = test_runner.fake_llm()

  await run(env, llm)

  tie = tie_of(await decisions(env))
  # The fake coordinator agrees with the deterministic balance choice.
  assert tie.payload['llm_used']
  assert tie.agent_id == tie.payload['ambiguity']['fallback']
  statuses = [e.payload['status'] for e in env.bus.of_type('debate.status')]
  assert statuses[-1] == 'finished'
