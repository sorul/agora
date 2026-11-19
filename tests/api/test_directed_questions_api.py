"""Startup settles the directed questions an ended debate left pending;
REST detail and the WebSocket snapshot list them."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from agora.debate.models import (
  Debate,
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.debate.questions import DirectedQuestion
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.question_repository import (
  SqliteDirectedQuestionRepository,
)
from agora.persistence.sqlite.transaction import transaction
from agora.personas.seed import seed_personas
from tests.api.helpers import PARTY_IDS


async def leave_a_pending_question(settings: Settings) -> None:
  """A stopped debate with a question still pending (a status written
  by a process that did not settle it)."""
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    debates = SqliteDebateRepository(conn)
    await debates.add(
      Debate(id='ended', topic='Tema', party_ids=tuple(PARTY_IDS[:2]))
    )
    row = Intervention(
      id='m1',
      debate_id='ended',
      round_number=1,
      sequence=1,
      speaker_id='moderator',
      kind=InterventionKind.MODERATOR,
      content='¿Y?',
      addressed_to=(PARTY_IDS[0],),
    )
    async with transaction(conn):
      await debates.insert_intervention(row)
      await SqliteDirectedQuestionRepository(conn).insert(
        DirectedQuestion(
          debate_id='ended',
          moderator_intervention_id='m1',
          target_party=PARTY_IDS[0],
          created_at=row.created_at,
        )
      )
    await conn.execute(
      'UPDATE debates SET status = ? WHERE id = ?',
      (DebateStatus.STOPPED.value, 'ended'),
    )
    await conn.commit()
  finally:
    await conn.close()


def test_startup_settles_questions_of_ended_debates(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  asyncio.run(leave_a_pending_question(settings))

  with TestClient(create_app(settings)) as client:
    detail = client.get('/api/debates/ended').json()
    with client.websocket_connect('/ws/debates/ended') as ws:
      snapshot = ws.receive_json()

  [question] = detail['directed_questions']
  assert question['moderator_intervention_id'] == 'm1'
  assert question['target_party'] == PARTY_IDS[0]
  assert question['status'] == 'cancelled'
  assert question['reason'] == 'debate_stopped'
  assert question['response_intervention_id'] is None
  assert question['resolved_at'] is not None
  assert snapshot['payload']['directed_questions'] == [question]
