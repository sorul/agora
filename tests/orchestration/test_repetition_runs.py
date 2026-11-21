"""Repetition detection on debate runs (FakeLLM, SQLite under
`tmp_path`): flags are persisted, announced and traced after the turn,
a repeated challenge is dropped, the flagged party is redirected and
deprioritized, the published text never changes and the check makes no
LLM call."""

import dataclasses
from typing import Any

from agora.debate.challenges import ChallengeStatus
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest
from agora.orchestration.prompts import repetition_note
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.repetition_flag_repository import (
  SqliteRepetitionFlagRepository,
)
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.personas.seed import load_personas
from tests.orchestration import test_runner
from tests.orchestration.test_runner import PARTY_IDS, Env

env = test_runner.env

A, B, C = PARTY_IDS[:3]
ACRONYMS = {p.party.id: p.party.acronym for p in load_personas()}
ASK = (
  f'@{ACRONYMS[B]} ¿cómo financiaría usted la vivienda pública que promete '
  'en su programa?'
)
ANSWERS = (
  'Con un recargo sobre la vivienda vacía y fondos europeos finalistas.',
  'Los alquileres bajarían con más oferta y un parque público estable.',
  'Proponemos avales para jóvenes y una ventanilla única municipal.',
  'Hace falta coordinar a las comunidades autónomas con plazos claros.',
)


class Scripted:
  """`A` always asks the same question to `B`; the others never
  repeat."""

  def __init__(self) -> None:
    self.base = SpanishDebateResponder()
    self.answers = 0
    self.prompts: dict[str, list[str]] = {}

  def __call__(self, request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'intervention':
      return self.base(request)
    agent = request.metadata['agent_id']
    self.prompts.setdefault(agent, []).append(request.messages[-1].content)
    if agent == A:
      return ASK
    self.answers += 1
    return ANSWERS[(self.answers - 1) % len(ANSWERS)]


def with_settings(env: Env, **update: Any) -> Env:
  return dataclasses.replace(
    env, settings=env.settings.model_copy(update=update)
  )


async def run(
  env: Env,
  responder: Scripted,
  *,
  rounds: int = 2,
  parties: tuple[str, ...] = (A, B),
) -> FakeLLM:
  await env.create(
    rounds=rounds,
    max_interventions_per_round=4,
    party_ids=parties,
    parallel_openings=False,
  )
  llm = FakeLLM(responder=responder)
  runner = env.runner(llm)
  await runner.start('d1')
  await runner.wait('d1')
  return llm


async def test_a_repeated_turn_is_flagged_stored_and_announced(
  env: Env,
) -> None:
  await run(env, Scripted())

  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  asks = [t for t in turns if t.speaker_id == A]
  assert len(asks) == 2
  # The published text is exactly what the model said, never rewritten.
  assert all(t.content == ASK for t in asks)
  flags = await SqliteRepetitionFlagRepository(env.conn).list_for_debate('d1')
  assert {(f.intervention_id, f.kind) for f in flags} == {
    (asks[1].id, 'exact'),
    (asks[1].id, 'repeated_challenge'),
  }
  exact = next(f for f in flags if f.kind == 'exact')
  assert exact.compared_intervention_id == asks[0].id
  assert exact.speaker_id == A and not exact.after_topic_change
  events = env.bus.of_type('intervention.flagged')
  assert [e.intervention_id for e in events] == [asks[1].id] * 2
  assert {e.payload['kind'] for e in events} == {'exact', 'repeated_challenge'}
  assert all(e.payload['reason'] for e in events)
  completed = [
    e
    for e in env.bus.of_type('intervention.completed')
    if e.intervention_id == asks[1].id
  ]
  assert completed[0].seq < events[0].seq
  traced = await SqliteTraceRepository(env.conn).list_for_debate('d1')
  repetition = [e for e in traced if e.kind == 'repetition']
  assert {e.payload['kind'] for e in repetition} == {
    'exact',
    'repeated_challenge',
  }
  assert all(e.intervention_id == asks[1].id for e in repetition)


async def test_a_repeated_challenge_is_dropped(env: Env) -> None:
  await run(env, Scripted())

  challenges = await SqliteChallengeRepository(env.conn).list_for_debate('d1')
  first, repeated = challenges
  assert first.status is ChallengeStatus.ANSWERED
  assert repeated.status is ChallengeStatus.DROPPED
  assert repeated.reason == 'repeated_answered'
  dropped = [
    e
    for e in env.bus.of_type('challenge.resolved')
    if e.payload['id'] == repeated.id
  ]
  assert dropped[0].payload['status'] == 'dropped'


async def test_the_flagged_party_is_redirected_and_deprioritized(
  env: Env,
) -> None:
  responder = Scripted()

  await run(
    with_settings(env, hybrid_coordination_enabled=False),
    responder,
    rounds=3,
    parties=(A, B, C),
  )

  turns = await SqliteDebateRepository(env.conn).list_interventions('d1')
  repeated = [t for t in turns if t.speaker_id == A][1]
  note = repetition_note(repeated.sequence)
  first, second, third = responder.prompts[A][:3]
  assert note not in first and note not in second
  assert note in third
  # The note references the turn by number, never quotes it.
  assert ASK not in note
  round_three = [t for t in turns if t.round_number == 3]
  # `A` and `B` tie on turns and `A` spoke less recently, but `A` was
  # flagged in its last turn: `B` goes first.
  assert round_three[0].speaker_id == B
  round_two = [t.speaker_id for t in turns if t.round_number == 2]
  assert round_two.index(A) < round_two.index(B)


async def test_the_check_makes_no_llm_call(env: Env) -> None:
  enabled = await run(env, Scripted())
  other = test_runner.Env(
    env.conn, env.saver, test_runner.RecordingBus(), env.settings
  )
  await env.conn.execute("DELETE FROM debates WHERE id = 'd1'")
  await env.conn.commit()
  disabled = await run(
    with_settings(other, repetition_detection_enabled=False), Scripted()
  )

  def calls(llm: FakeLLM) -> list[tuple[str, str]]:
    return [
      (r.metadata.get('purpose', ''), r.metadata.get('agent_id', ''))
      for r in llm.requests
    ]

  assert calls(enabled) == calls(disabled)
  assert {p for p, _ in calls(enabled)} <= {
    'intervention',
    'claim_extraction',
    'fact_check',
  }


async def test_disabled_detection_flags_nothing(env: Env) -> None:
  await run(with_settings(env, repetition_detection_enabled=False), Scripted())

  flags = await SqliteRepetitionFlagRepository(env.conn).list_for_debate('d1')
  assert flags == []
  assert env.bus.of_type('intervention.flagged') == []
  challenges = await SqliteChallengeRepository(env.conn).list_for_debate('d1')
  assert all(c.status is not ChallengeStatus.DROPPED for c in challenges)
