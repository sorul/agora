"""Stopping a debate through the runner closes its pending challenges
(brief §11), in the transaction of the `stopped` status change."""

from agora.debate.challenges import ChallengeStatus
from agora.debate.models import DebateStatus
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from tests.orchestration import test_runner
from tests.orchestration.test_challenges import seed_challenge
from tests.orchestration.test_directed_questions import paused_at
from tests.orchestration.test_runner import PARTY_IDS, Env, fake_llm

env = test_runner.env

A, B = PARTY_IDS[:2]


async def test_stop_expires_pending_challenges_with_a_reason(env: Env) -> None:
  await paused_at(env, (A, B), number=2)
  pending = await seed_challenge(env, A, B, 2, 'seed3')
  runner = env.runner(fake_llm())

  assert await runner.stop('d1') is True
  # A second stop changes nothing.
  assert await runner.stop('d1') is False

  assert (await env.debate()).status is DebateStatus.STOPPED
  [row] = await SqliteChallengeRepository(env.conn).list_for_debate('d1')
  assert row.id == pending.id
  assert row.status is ChallengeStatus.EXPIRED
  assert row.reason == 'debate_stopped'
  assert row.resolved_round == 2
