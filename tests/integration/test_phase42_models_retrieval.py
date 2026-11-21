"""Phase 4.2 end to end: the per-party retrieval quota, the model catalog
with its per-debate word limits and the verifier's truncation retry,
through the real app, REST and the debate WebSocket. A scripted
`FakeLLM`, the hashing embedder, Qdrant local mode and SQLite under
`tmp_path` (no network, no paid calls).
"""

import json
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse
from tests.api.helpers import PARTY_IDS, create_debate
from tests.api.test_documentary_debates import upload_programs
from tests.api.test_moderator_commands import is_ack

QUESTION = '¿Cómo mejorar el transporte público?'
PARTY_A, PARTY_B = PARTY_IDS[:2]
FLASH = 'gemini/gemini-flash-latest'
# Party A's programme restates the question in every chunk, so the global
# ranking always prefers it; party B's barely shares a word with it.
PROGRAM_A = 'Mejorar el transporte público: más transporte público. ' * 12
PROGRAM_B = 'Autobuses eléctricos de bajo coste en cada barrio. ' * 3


class ScriptedLLM(FakeLLM):
  """The fake Spanish responder; the first `cut_extractions` claim
  extractions come back cut at `max_tokens` (open JSON, `length`)."""

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())
    self.cut_extractions = 0

  async def complete(self, request: LLMRequest) -> LLMResponse:
    response = await super().complete(request)
    purpose = request.metadata.get('purpose')
    if purpose == 'claim_extraction' and self.cut_extractions > 0:
      self.cut_extractions -= 1
      return response.model_copy(
        update={'content': response.content[:15], 'finish_reason': 'length'}
      )
    return response

  def extraction_tokens(self) -> list[int | None]:
    return [
      r.max_tokens
      for r in self.requests
      if r.metadata.get('purpose') == 'claim_extraction'
    ]


def base_settings(tmp_path: Path, **overrides: Any) -> Settings:
  values: dict[str, Any] = {
    'data_dir': tmp_path / 'data',
    'embedding_backend': 'hashing',
    'retrieval_min_score': 0.05,
    **overrides,
  }
  return Settings(_env_file=None, **values)


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> ScriptedLLM:
  fake = ScriptedLLM()
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: fake)
  return fake


AppFactory = Callable[..., TestClient]


@pytest.fixture
def app(tmp_path: Path, llm: ScriptedLLM) -> Iterator[AppFactory]:
  """Opens the app with settings overrides; closed at teardown."""
  opened: list[TestClient] = []

  def open_app(**overrides: Any) -> TestClient:
    client = TestClient(create_app(base_settings(tmp_path, **overrides)))
    client.__enter__()
    opened.append(client)
    return client

  yield open_app
  for client in opened:
    client.__exit__(None, None, None)


# Helpers ------------------------------------------------------------------


def database(client: TestClient) -> Path:
  settings: Settings = client.app.state.settings  # type: ignore[attr-defined]
  return settings.database_path


def upload(client: TestClient, name: str, party_id: str, text: str) -> str:
  response = client.post(
    '/api/documents',
    files={'file': (name, text.encode())},
    data={'party_id': party_id},
  )
  assert response.status_code == 201, response.text
  assert response.json()['document']['status'] == 'indexed'
  return str(response.json()['document']['id'])


def run(
  client: TestClient,
  debate_id: str,
  command: str = 'start',
  until: str = 'finished',
) -> list[dict[str, Any]]:
  """Send `command` and read until its ack and a `debate.status` of
  `until` arrived (in either order)."""
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': command, 'command_id': f'c-{command}'})
    messages: list[dict[str, Any]] = []
    acked = reached = False
    while not (acked and reached):
      message = ws.receive_json()
      messages.append(message)
      acked = acked or is_ack(message)
      reached = reached or (
        message['type'] == 'debate.status'
        and message['payload']['status'] == until
      )
      assert len(messages) < 5000, 'expected status never arrived'
  return messages


def detail(client: TestClient, debate_id: str) -> dict[str, Any]:
  response = client.get(f'/api/debates/{debate_id}')
  assert response.status_code == 200, response.text
  return dict(response.json())


def retrieved_documents(client: TestClient, debate_id: str) -> dict[str, Any]:
  """Document ids each party's turns retrieved (from `retrieval_logs`)."""
  with sqlite3.connect(database(client)) as conn:
    rows = conn.execute(
      'SELECT agent_id, chunk_ids FROM retrieval_logs WHERE debate_id = ?',
      (debate_id,),
    ).fetchall()
  found: dict[str, set[str]] = {}
  for agent_id, chunk_ids in rows:
    docs = {c.rsplit(':', 1)[0] for c in json.loads(chunk_ids)}
    found.setdefault(agent_id, set()).update(docs)
  return found


def fact_check_records(client: TestClient, debate_id: str) -> list[Any]:
  with sqlite3.connect(database(client)) as conn:
    return conn.execute(
      'SELECT purpose, round_number FROM cost_records'
      " WHERE debate_id = ? AND agent_id = 'fact_checker' ORDER BY rowid",
      (debate_id,),
    ).fetchall()


def create(client: TestClient, **config: Any) -> Any:
  return client.post(
    '/api/debates',
    json={
      'question': QUESTION,
      'party_ids': [PARTY_A, PARTY_B],
      'config': {
        'grounding_mode': 'simulation',
        'pause_after_each_intervention': False,
        **config,
      },
    },
  )


# 1. Per-party retrieval quota ----------------------------------------------


@pytest.mark.parametrize(
  ('share', 'b_sees_its_own'), [(0.5, True), (0.0, False)]
)
def test_the_speaking_party_retrieves_its_own_programme(
  app: AppFactory, share: float, b_sees_its_own: bool
) -> None:
  # Two slots: with the 0.5 share one is reserved for the speaker's
  # party; with 0 (the control) A's programme takes both for everyone.
  client = app(
    retrieval_top_k=2,
    retrieval_min_score=-1.0,
    chunk_size=200,
    chunk_overlap=0,
    retrieval_max_context_chars=4000,
    retrieval_own_party_share=share,
  )
  doc_a = upload(client, 'programa_a.txt', PARTY_A, PROGRAM_A)
  doc_b = upload(client, 'programa_b.txt', PARTY_B, PROGRAM_B)
  debate_id = create_debate(
    client,
    party_ids=[PARTY_A, PARTY_B],
    grounding_mode='documentary',
    max_words_per_intervention=40,
    max_interventions_per_round=2,
    fact_check_enabled=False,
  )

  run(client, debate_id)

  found = retrieved_documents(client, debate_id)
  assert found[PARTY_A] == {doc_a}
  assert (doc_b in found[PARTY_B]) is b_sees_its_own
  if b_sees_its_own:
    # The reserved slot holds B's passage; the other one is still A's.
    assert found[PARTY_B] == {doc_a, doc_b}
    turn_b = next(
      t
      for t in detail(client, debate_id)['interventions']
      if t['speaker_id'] == PARTY_B
    )
    assert doc_b in {c['document_id'] for c in turn_b['citations']}


# 2. Model catalog and per-debate model --------------------------------------


def test_fake_mode_lists_the_fake_model_and_validates_creation(
  app: AppFactory,
) -> None:
  client = app()

  models = client.get('/api/models').json()
  ok = create(client, model='fake/debate', max_words_per_intervention=120)
  unknown = create(client, model=FLASH)

  assert [
    (m['id'], m['min_words'], m['max_words'], m['default']) for m in models
  ] == [('fake/debate', 20, 2000, True)]
  assert ok.status_code == 201
  assert ok.json()['config']['model'] == 'fake/debate'
  assert (
    detail(client, ok.json()['id'])['debate']['config']['model']
    == 'fake/debate'
  )
  assert unknown.status_code == 422
  [error] = unknown.json()['detail']
  assert error['loc'] == ['body', 'config', 'model']
  assert error['msg'] == 'El modelo seleccionado no está disponible.'


def test_words_outside_the_model_range_are_rejected_in_spanish(
  app: AppFactory,
) -> None:
  # Fake backend with a curated default: its catalog range applies.
  client = app(default_model=FLASH)

  models = client.get('/api/models').json()
  inside = create(client, model=FLASH, max_words_per_intervention=400)
  outside = create(client, model=FLASH, max_words_per_intervention=401)

  assert (models[0]['id'], models[0]['min_words'], models[0]['max_words']) == (
    FLASH,
    60,
    400,
  )
  assert inside.status_code == 201
  assert outside.status_code == 422
  [error] = outside.json()['detail']
  assert error['loc'] == ['body', 'config', 'max_words_per_intervention']
  assert error['msg'] == (
    'Con Gemini Flash (recomendado), las palabras por intervención'
    ' deben estar entre 60 y 400.'
  )


def test_a_historical_config_without_a_model_still_runs(
  app: AppFactory, llm: ScriptedLLM
) -> None:
  client = app()
  debate_id = create_debate(
    client, party_ids=[PARTY_A, PARTY_B], max_interventions_per_round=2
  )
  # As stored before Phase 4.2: no `model` key at all.
  with sqlite3.connect(database(client)) as conn:
    conn.execute(
      "UPDATE debates SET config = json_remove(config, '$.model') WHERE id = ?",
      (debate_id,),
    )
  assert detail(client, debate_id)['debate']['config']['model'] is None

  run(client, debate_id)

  assert detail(client, debate_id)['debate']['status'] == 'finished'
  turns = [r for r in llm.requests if r.metadata['purpose'] == 'intervention']
  assert turns
  assert {r.model for r in turns} == {'fake/debate'}


# 3. Truncation-aware verifier -----------------------------------------------


def documentary_debate(client: TestClient) -> str:
  upload_programs(client)
  return create_debate(
    client,
    party_ids=[PARTY_A, PARTY_B],
    grounding_mode='documentary',
    max_words_per_intervention=40,
    max_interventions_per_round=2,
  )


def test_a_cut_extraction_is_retried_and_the_round_verified(
  app: AppFactory, llm: ScriptedLLM
) -> None:
  client = app()
  debate_id = documentary_debate(client)
  llm.cut_extractions = 1

  messages = run(client, debate_id)

  verified = [m['payload'] for m in messages if m['type'] == 'round.verified']
  assert [(v['round_number'], v['status']) for v in verified] == [
    (1, 'completed')
  ]
  first, retry = llm.extraction_tokens()
  assert first is not None and retry == first * 2
  extraction = [
    r
    for r in fact_check_records(client, debate_id)
    if r[0] == 'claim_extraction'
  ]
  assert extraction == [('claim_extraction', 1), ('claim_extraction', 1)]


def test_cut_twice_awaits_the_moderator_then_retry_verifies(
  app: AppFactory, llm: ScriptedLLM
) -> None:
  client = app()
  debate_id = documentary_debate(client)
  llm.cut_extractions = 2

  run(client, debate_id, until='awaiting_verification')

  data = detail(client, debate_id)
  assert data['debate']['status'] == 'awaiting_verification'
  [failed] = data['verifications']
  assert (failed['status'], failed['error']) == (
    'failed',
    'truncated_output: claim_extraction',
  )

  run(client, debate_id, command='retry_verification')

  data = detail(client, debate_id)
  assert data['debate']['status'] == 'finished'
  [verification] = data['verifications']
  assert verification['status'] == 'completed'
  assert [a['status'] for a in verification['attempts']] == [
    'failed',
    'completed',
  ]
  assert len(llm.extraction_tokens()) == 3
