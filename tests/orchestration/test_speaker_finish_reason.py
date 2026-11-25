"""A provider cut of a speaker turn is logged, with no other effect."""

import logging

import pytest

from agora.debate.models import DebateStatus
from agora.llm.fake import FakeLLM
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from tests.orchestration import test_runner
from tests.orchestration.test_runner import Env, run_until

env = test_runner.env

WORDS = 'Una respuesta breve que el proveedor cortó'


async def run(env: Env, finish_reason: str) -> None:
  await env.create(max_words_per_intervention=20)
  runner = env.runner(
    FakeLLM(responder=lambda _: WORDS, finish_reason=finish_reason)
  )
  await runner.start('d1')
  await run_until(env, runner, rounds=1)


async def test_length_cut_turns_are_logged(
  env: Env, caplog: pytest.LogCaptureFixture
) -> None:
  with caplog.at_level(logging.WARNING, logger='agora.orchestration.graph'):
    await run(env, 'length')

  assert (await env.debate()).status is DebateStatus.STOPPED
  interventions = await SqliteDebateRepository(env.conn).list_interventions(
    'd1'
  )
  party_turns = [i for i in interventions if i.is_party_turn]
  assert party_turns
  assert all(i.content == WORDS and not i.truncated for i in party_turns)
  warnings = [
    r.getMessage()
    for r in caplog.records
    if r.levelno == logging.WARNING and 'cut by the provider' in r.getMessage()
  ]
  assert len(warnings) == len(party_turns)
  first = party_turns[0]
  assert any(
    'd1' in w and 'round 1' in w and first.speaker_id in w for w in warnings
  )


async def test_complete_turns_log_nothing(
  env: Env, caplog: pytest.LogCaptureFixture
) -> None:
  with caplog.at_level(logging.WARNING, logger='agora.orchestration.graph'):
    await run(env, 'stop')

  assert not [r for r in caplog.records if 'cut by the provider' in r.message]
