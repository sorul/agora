"""Directed moderator questions on debate runs (FakeLLM, SQLite under
`tmp_path`): accepted for any party of the debate, scheduled
from the `directed_questions` table, answered by exactly one turn, and
always settled when the debate ends."""

import asyncio
from collections.abc import Sequence
from typing import Any

from agora.api.queries import load_debate_detail
from agora.debate.commands import ModeratorCommand
from agora.debate.models import (
  DebateStatus,
  Intervention,
  InterventionKind,
  ModeratorMessageKind,
  RoundStatus,
)
from agora.debate.questions import (
  DirectedQuestion,
  DirectedQuestionStatus,
)
from agora.orchestration.directed_questions import settle_terminal_questions
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.question_repository import (
  SqliteDirectedQuestionRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.transaction import transaction
from agora.shared.types import utc_now
from tests.orchestration import test_runner
from tests.orchestration.test_moderation import (
  ask,
  prompt,
  service,
  started,
  stored,
  turns,
)
from tests.orchestration.test_pause_resume import (
  GatedBus,
  start_and_pause_mid_stream,
)
from tests.orchestration.test_runner import (
  PARTY_IDS,
  Env,
  FailingLLM,
  fake_llm,
  run_until,
)

env = test_runner.env

A, B = PARTY_IDS[:2]
PENDING = DirectedQuestionStatus.PENDING
ANSWERED = DirectedQuestionStatus.ANSWERED
CANCELLED = DirectedQuestionStatus.CANCELLED
UNANSWERABLE = DirectedQuestionStatus.UNANSWERABLE


async def questions(env: Env) -> list[DirectedQuestion]:
  return await SqliteDirectedQuestionRepository(env.conn).list_for_debate('d1')


def updates(env: Env) -> list[dict[str, Any]]:
  return [e.payload for e in env.bus.of_type('question.updated')]


async def assert_none_pending_if_terminal(env: Env) -> None:
  debate = await env.debate()
  if debate.status in (
    DebateStatus.STOPPED,
    DebateStatus.STOPPED,
    DebateStatus.FAILED,
  ):
    assert all(q.status is not PENDING for q in await questions(env))


async def paused_at(
  env: Env,
  speakers: Sequence[str],
  *,
  number: int = 1,
  round_status: RoundStatus = RoundStatus.RUNNING,
  status: DebateStatus = DebateStatus.PAUSED,
) -> None:
  """A two-party debate stored as if a run had stopped in round
  `number` after `speakers` took its turns (earlier rounds completed)."""
  await env.create(party_ids=(A, B))
  debates = SqliteDebateRepository(env.conn)
  rounds_repo = SqliteRoundRepository(env.conn)
  await debates.update_status('d1', DebateStatus.RUNNING)
  sequence = 0
  for current in range(1, number + 1):
    await rounds_repo.start_round('d1', current)
    played = speakers if current == number else (A, B)
    for speaker in played:
      sequence += 1
      await debates.append_intervention(
        Intervention(
          id=f'seed{sequence}',
          debate_id='d1',
          round_number=current,
          sequence=sequence,
          speaker_id=speaker,
          kind=InterventionKind.REPLY,
          content='Texto de prueba.',
        )
      )
    if current < number or round_status is RoundStatus.COMPLETED:
      await rounds_repo.complete_round('d1', current)
  reason = 'moderator_pause' if status is DebateStatus.PAUSED else None
  await debates.update_status('d1', status, reason=reason)


def message(command_id: str, text: str, to: str) -> ModeratorCommand:
  return ModeratorCommand(
    type='moderator_message',
    command_id=command_id,
    payload={'text': text, 'addressed_to': to},
  )


async def test_question_with_allowance_is_answered_next(env: Env) -> None:
  await env.create()
  llm = fake_llm(delay=0.005)
  runner = env.runner(llm)
  await start_and_pause_mid_stream(env, runner, completed=2)
  target = turns(await stored(env))[-1].speaker_id
  turns_before = len(started(env))

  row = await runner.moderate('d1', ask('¿Cómo lo financiaría?', target))

  [question] = await questions(env)
  assert question.status is PENDING
  assert question.moderator_intervention_id == row.id
  assert question.target_party == target
  assert question.response_intervention_id is None
  await runner.resume('d1')
  await run_until(env, runner, rounds=2)

  [question] = await questions(env)
  resumed = started(env)[turns_before:]
  assert resumed[0]['reason'] == 'moderator_priority'
  assert question.status is ANSWERED
  assert question.response_intervention_id == resumed[0]['intervention_id']
  assert question.resolved_at is not None
  assert question.reason is None
  assert [u['status'] for u in updates(env)] == ['pending', 'answered']
  assert set(updates(env)[-1]) == {
    'id',
    'moderator_intervention_id',
    'target_party',
    'status',
    'response_intervention_id',
    'reason',
    'created_at',
    'resolved_at',
  }
  assert updates(env)[-1]['id'] == question.id


async def test_a_party_that_spoke_often_is_still_directed_next(
  env: Env,
) -> None:
  # There is no per-party turn limit: A took three turns and still
  # answers the question next.
  await paused_at(env, (A, A, A))
  runner = env.runner(fake_llm())

  record = await service(env, runner).handle(
    'd1', message('q1', '¿Y el déficit?', A)
  )
  await runner.resume('d1')
  await run_until(env, runner, rounds=3)

  assert record.status == 'accepted'
  [question] = await questions(env)
  rows = await stored(env)
  response = next(i for i in rows if i.id == question.response_intervention_id)
  assert question.status is ANSWERED
  assert response.speaker_id == A
  assert response.round_number == 1
  assert turns(rows)[3].id == response.id


async def test_question_in_a_full_round_is_accepted_and_answered(
  env: Env,
) -> None:
  await paused_at(env, (A, B))
  runner = env.runner(fake_llm())

  record = await service(env, runner).handle(
    'd1', message('q1', '¿Y el déficit?', A)
  )
  await runner.resume('d1')
  await run_until(env, runner, rounds=3)

  assert record.status == 'accepted'
  [question] = await questions(env)
  assert question.status is ANSWERED
  rows = await stored(env)
  following = [i for i in turns(rows) if i.sequence > 2]
  assert following[0].id == question.response_intervention_id


async def test_question_after_a_round_closed_is_answered_in_the_next(
  env: Env,
) -> None:
  await paused_at(
    env,
    (A, B),
    round_status=RoundStatus.COMPLETED,
    status=DebateStatus.PAUSED,
  )
  runner = env.runner(fake_llm())

  record = await service(env, runner).handle('d1', message('q1', '¿Y?', B))
  await runner.resume('d1')
  await run_until(env, runner, rounds=3)

  assert record.status == 'accepted'
  [question] = await questions(env)
  rows = await stored(env)
  response = next(i for i in rows if i.id == question.response_intervention_id)
  assert question.status is ANSWERED
  assert response.speaker_id == B
  assert response.round_number == 2


async def test_question_to_a_non_participant_is_rejected(env: Env) -> None:
  await paused_at(env, (A,))
  runner = env.runner(fake_llm())

  record = await service(env, runner).handle(
    'd1', message('q1', '¿Y?', PARTY_IDS[2])
  )

  assert record.code == 'invalid_recipient'
  assert await questions(env) == []


async def test_restart_keeps_the_question_pending_until_resumed(
  env: Env,
) -> None:
  await paused_at(env, (A, B), status=DebateStatus.RUNNING)
  # A run that died with the process: no task, the debate still running.
  await env.runner(fake_llm()).moderate('d1', ask('¿Y el empleo?', A))
  # What startup recovery leaves (no checkpoint here, so set directly).
  await SqliteDebateRepository(env.conn).update_status(
    'd1', DebateStatus.INTERRUPTED, reason='server_crash'
  )
  await settle_terminal_questions(
    SqliteDirectedQuestionRepository(env.conn), env.bus
  )

  assert (await env.debate()).status is DebateStatus.INTERRUPTED
  [question] = await questions(env)
  assert question.status is PENDING

  restarted = env.runner(fake_llm())
  await restarted.resume('d1')
  await run_until(env, restarted, rounds=1)

  [question] = await questions(env)
  assert question.status is ANSWERED
  response = next(
    i for i in await stored(env) if i.id == question.response_intervention_id
  )
  assert response.speaker_id == A


async def test_two_questions_to_one_party_take_two_turns(env: Env) -> None:
  await paused_at(env, (B,))
  llm = fake_llm()
  runner = env.runner(llm)
  first = await runner.moderate('d1', ask('¿Primera?', A))
  second = await runner.moderate('d1', ask('¿Segunda?', A))

  await runner.resume('d1')
  await run_until(env, runner, rounds=1)

  by_row = {q.moderator_intervention_id: q for q in await questions(env)}
  q1, q2 = by_row[first.id], by_row[second.id]
  assert q1.status is ANSWERED and q2.status is ANSWERED
  assert q1.response_intervention_id != q2.response_intervention_id
  rows = {i.id: i for i in await stored(env)}
  r1 = rows[q1.response_intervention_id or '']
  r2 = rows[q2.response_intervention_id or '']
  assert r1.speaker_id == A and r2.speaker_id == A
  # Latest first: the second question is answered first.
  assert r2.sequence < r1.sequence
  # Each prompt presented exactly the question its turn answered.
  directed = 'El moderador se ha dirigido a ti con una pregunta: '
  answering = [p for p in map(prompt, llm.requests) if directed in p]
  assert f'{directed}«¿Segunda?»' in answering[0]
  assert f'{directed}«¿Primera?»' in answering[1]
  assert len(answering) == 2


async def test_a_question_created_during_a_turn_is_not_resolved_by_it(
  env: Env,
) -> None:
  env.bus = GatedBus('intervention.token')
  await env.create(parallel_openings=False)
  runner = env.runner(fake_llm())
  await runner.start('d1')
  await asyncio.wait_for(env.bus.reached.wait(), 30)
  [live] = started(env)
  speaker = live['party_id']
  # Written after the prompt was built, without cutting the turn (as a
  # row landing right before the turn is stored would).
  row = Intervention(
    id='late',
    debate_id='d1',
    round_number=1,
    sequence=live['sequence'] + 1,
    speaker_id='moderator',
    kind=InterventionKind.MODERATOR,
    content='¿Tarde?',
    addressed_to=(speaker,),
    message_kind=ModeratorMessageKind.QUESTION,
  )
  repo = SqliteDirectedQuestionRepository(env.conn)
  async with transaction(env.conn):
    await SqliteDebateRepository(env.conn).insert_intervention(row)
    await repo.insert(
      DirectedQuestion(
        debate_id='d1',
        moderator_intervention_id='late',
        target_party=speaker,
        created_at=row.created_at,
      )
    )
  env.bus.release.set()
  await run_until(env, runner, rounds=1)

  [question] = await questions(env)
  assert question.response_intervention_id != live['intervention_id']
  # Answered by a later turn of the same speaker.
  assert question.status is ANSWERED
  rows = {i.id: i for i in await stored(env)}
  response = rows[question.response_intervention_id or '']
  assert response.speaker_id == speaker
  assert response.sequence > live['sequence']
  await assert_none_pending_if_terminal(env)


async def test_stop_cancels_pending_questions(env: Env) -> None:
  await paused_at(env, (A, A, A))
  runner = env.runner(fake_llm())
  await runner.moderate('d1', ask('¿Y?', A))

  assert await runner.stop('d1') is True

  [question] = await questions(env)
  assert question.status is CANCELLED
  assert question.reason == 'debate_stopped'
  assert question.resolved_at is not None
  assert updates(env)[-1]['status'] == 'cancelled'
  assert updates(env)[-1]['reason'] == 'debate_stopped'


async def test_many_questions_to_one_party_are_all_answered(env: Env) -> None:
  # No limit caps the turns: three questions to A take three A turns,
  # and the round stays open while a directed question is pending.
  await paused_at(env, ())
  runner = env.runner(fake_llm())
  asked = [await runner.moderate('d1', ask(f'¿A {n}?', A)) for n in range(3)]

  await runner.resume('d1')
  await run_until(env, runner, rounds=3)

  by_row = {q.moderator_intervention_id: q for q in await questions(env)}
  assert [by_row[row.id].status for row in asked] == [ANSWERED] * 3
  rows = {i.id: i for i in await stored(env)}
  answers = [
    rows[by_row[row.id].response_intervention_id or ''] for row in asked
  ]
  assert {a.speaker_id for a in answers} == {A}
  assert {a.round_number for a in answers} == {1}
  await assert_none_pending_if_terminal(env)


async def test_directive_serves_the_latest_question_first(env: Env) -> None:
  await paused_at(env, (A, B, A, A, A))
  runner = env.runner(fake_llm())
  to_b = await runner.moderate('d1', ask('¿Para B?', B))
  to_a = await runner.moderate('d1', ask('¿Para A?', A))

  await runner.resume('d1')
  await run_until(env, runner, rounds=3)

  by_row = {q.moderator_intervention_id: q for q in await questions(env)}
  rows = {i.id: i for i in await stored(env)}
  b_answer = rows[by_row[to_b.id].response_intervention_id or '']
  a_answer = rows[by_row[to_a.id].response_intervention_id or '']
  # The latest pending question directs the turn; older ones follow.
  assert a_answer.speaker_id == A
  assert b_answer.speaker_id == B
  assert a_answer.sequence < b_answer.sequence
  assert a_answer.round_number == b_answer.round_number == 1


async def test_terminal_status_announces_a_question_committed_late(
  env: Env, monkeypatch: Any
) -> None:
  await paused_at(env, (A, A, A))
  runner = env.runner(fake_llm())
  update_status = SqliteDebateRepository.update_status

  async def insert_then_update(
    self: SqliteDebateRepository,
    debate_id: str,
    status: DebateStatus,
    **kwargs: Any,
  ) -> Any:
    if status is DebateStatus.STOPPED:
      # A question committed right before the terminal status write.
      async with transaction(env.conn):
        await SqliteDirectedQuestionRepository(env.conn).insert(
          DirectedQuestion(
            debate_id='d1',
            moderator_intervention_id='seed3',
            target_party=A,
            created_at=utc_now(),
          )
        )
    return await update_status(self, debate_id, status, **kwargs)

  monkeypatch.setattr(
    SqliteDebateRepository, 'update_status', insert_then_update
  )

  assert await runner.stop('d1') is True

  [question] = await questions(env)
  assert question.status is CANCELLED
  assert [(u['id'], u['status']) for u in updates(env)] == [
    (question.id, 'cancelled')
  ]


async def test_answer_refuses_another_debate_or_speaker(env: Env) -> None:
  await paused_at(env, (A, B))
  await env.runner(fake_llm()).moderate('d1', ask('¿Y?', A))
  repo = SqliteDirectedQuestionRepository(env.conn)
  [question] = await questions(env)
  qid = question.id
  assert qid is not None

  wrong_debate = await repo.answer(qid, 'seed2', debate_id='other', speaker=A)
  wrong_speaker = await repo.answer(qid, 'seed2', debate_id='d1', speaker=B)
  await env.conn.commit()

  assert wrong_debate is None
  assert wrong_speaker is None
  [question] = await questions(env)
  assert question.status is PENDING
  right = await repo.answer(qid, 'seed2', debate_id='d1', speaker=A)
  await env.conn.commit()
  assert right is not None
  assert right.status is ANSWERED


async def test_failure_cancels_pending_questions(env: Env) -> None:
  await paused_at(env, (A, A, A))
  await env.runner(fake_llm()).moderate('d1', ask('¿Y?', A))
  runner = env.runner(FailingLLM())

  await runner.resume('d1')
  await run_until(env, runner, rounds=2)

  assert (await env.debate()).status is DebateStatus.FAILED
  [question] = await questions(env)
  assert question.status is CANCELLED
  assert question.reason == 'debate_failed'


async def test_recovery_settles_questions_of_terminal_debates(
  env: Env,
) -> None:
  await paused_at(env, (A, A, A))
  await env.runner(fake_llm()).moderate('d1', ask('¿Y?', A))
  # A paused debate keeps its pending question.
  repo = SqliteDirectedQuestionRepository(env.conn)
  assert await settle_terminal_questions(repo, env.bus) == []
  # A terminal status written without settling (an older process).
  await env.conn.execute(
    "UPDATE debates SET status = 'finished' WHERE id = 'd1'"
  )
  await env.conn.commit()

  settled = await settle_terminal_questions(repo, env.bus)
  again = await settle_terminal_questions(repo, env.bus)

  [question] = await questions(env)
  assert [q.id for q in settled] == [question.id]
  assert again == []
  assert question.status is UNANSWERABLE
  assert question.reason == 'no_turns_left'
  assert updates(env)[-1]['status'] == 'unanswerable'


async def test_detail_and_snapshot_list_the_questions(env: Env) -> None:
  await paused_at(env, (A, A, A))
  row = await env.runner(fake_llm()).moderate('d1', ask('¿Y?', A))

  detail = await load_debate_detail(env.conn, 'd1')

  assert detail is not None
  [question] = await questions(env)
  [listed] = detail.model_dump(mode='json')['directed_questions']
  assert listed == {
    'id': question.id,
    'moderator_intervention_id': row.id,
    'target_party': A,
    'status': 'pending',
    'response_intervention_id': None,
    'reason': None,
    'created_at': listed['created_at'],
    'resolved_at': None,
  }
  assert listed == updates(env)[-1]
