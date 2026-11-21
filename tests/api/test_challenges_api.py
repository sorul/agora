"""`GET /api/debates/{id}/challenges` lists a debate's challenges."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from agora.debate.challenges import Challenge
from agora.debate.models import Debate, Intervention, InterventionKind
from agora.persistence.sqlite.challenge_repository import (
  SqliteChallengeRepository,
)
from agora.persistence.sqlite.database import apply_migrations, open_database
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.persona_repository import SqlitePersonaRepository
from agora.persistence.sqlite.transaction import transaction
from agora.personas.seed import seed_personas
from tests.api.helpers import PARTY_IDS


async def store_a_challenge(settings: Settings) -> None:
  conn = await open_database(settings.database_path)
  try:
    await apply_migrations(conn)
    await seed_personas(SqlitePersonaRepository(conn))
    debates = SqliteDebateRepository(conn)
    await debates.add(
      Debate(id='d1', topic='Tema', party_ids=tuple(PARTY_IDS[:2]))
    )
    row = Intervention(
      id='t1',
      debate_id='d1',
      round_number=1,
      sequence=1,
      speaker_id=PARTY_IDS[0],
      kind=InterventionKind.OPENING,
      content='¿Lo explica?',
    )
    async with transaction(conn):
      await debates.insert_intervention(row)
      await SqliteChallengeRepository(conn).insert(
        Challenge(
          debate_id='d1',
          source_intervention_id='t1',
          source_agent_id=PARTY_IDS[0],
          target_agent_id=PARTY_IDS[1],
          kind='question',
          round_number=1,
        )
      )
  finally:
    await conn.close()


def test_challenges_are_listed_and_unknown_debates_404(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path / 'data')
  asyncio.run(store_a_challenge(settings))

  with TestClient(create_app(settings)) as client:
    listed = client.get('/api/debates/d1/challenges')
    missing = client.get('/api/debates/nope/challenges')

  assert listed.status_code == 200
  [challenge] = listed.json()
  assert challenge['source_agent_id'] == PARTY_IDS[0]
  assert challenge['target_agent_id'] == PARTY_IDS[1]
  assert (challenge['kind'], challenge['status']) == ('question', 'pending')
  assert challenge['target_intervention_id'] is None
  assert missing.status_code == 404
