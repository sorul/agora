"""Phase 4 moderation end to end: the real app, REST and the debate
WebSocket, with a scripted `FakeLLM`, the hashing embedder, Qdrant local
mode and SQLite under `tmp_path` (no network, no paid calls).

`ScenarioLLM` can hold speaker streams after their first word and
fact-check calls before they answer (`threading.Event`s, since the app
runs its loop in the TestClient's thread), so a pause, a moderator
message or a reconnect lands at a known point instead of racing a fast
fake stream.
"""

import asyncio
import hashlib
import sqlite3
import threading
import time
from collections.abc import AsyncIterator, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.llm.errors import LLMProviderError
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import LLMRequest, LLMResponse, StreamEvent
from tests.api.helpers import PARTY_IDS, create_debate
from tests.api.test_documentary_debates import upload_programs
from tests.api.test_moderator_commands import is_ack, stored_commands

QUESTION = '¿Cómo mejorar el transporte público?'
NEW_TOPIC = 'Movilidad: ¿más metro o más autobuses eléctricos?'
PARTIES = PARTY_IDS[:2]
MODERATOR = 'moderator'
HOLD_LIMIT_SECONDS = 30.0


async def _wait_while(flag: threading.Event) -> None:
  """Block while `flag` is set (bounded, so a failing test never hangs
  the app's shutdown)."""
  deadline = time.monotonic() + HOLD_LIMIT_SECONDS
  while flag.is_set() and time.monotonic() < deadline:
    await asyncio.sleep(0.005)


class ScenarioLLM(FakeLLM):
  """The fake Spanish responder for turns and fact-checks.

  - `hold_turns`: while set, a speaker stream stops after its first
    word (the turn is live, its first token published).
  - `hold_checks`: while set, claim extraction / verification calls wait.
  - `fail_checks`: fact-check calls fail at the provider.
  """

  def __init__(self) -> None:
    super().__init__(responder=SpanishDebateResponder())
    self.hold_turns = threading.Event()
    self.hold_checks = threading.Event()
    self.fail_checks = False

  async def complete(self, request: LLMRequest) -> LLMResponse:
    if request.metadata.get('purpose') in FACT_CHECK_PURPOSES:
      await _wait_while(self.hold_checks)
      if self.fail_checks:
        self.requests.append(request)
        raise LLMProviderError('fallo del proveedor', model='x')
    return await super().complete(request)

  async def stream(self, request: LLMRequest) -> AsyncIterator[StreamEvent]:
    async for event in super().stream(request):
      yield event
      await _wait_while(self.hold_turns)

  def turn_requests(self) -> list[LLMRequest]:
    return [
      r for r in self.requests if r.metadata.get('purpose') == 'intervention'
    ]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    embedding_backend='hashing',
    retrieval_min_score=0.05,
  )


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> ScenarioLLM:
  fake = ScenarioLLM()
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: fake)
  return fake


@pytest.fixture
def client(settings: Settings, llm: ScenarioLLM) -> Iterator[TestClient]:
  with TestClient(create_app(settings)) as test_client:
    yield test_client


# Helpers ------------------------------------------------------------------


def documentary(client: TestClient, **config: Any) -> str:
  upload_programs(client)
  return create_debate(
    client,
    party_ids=PARTIES,
    max_words_per_intervention=40,
    **config,
  )


def command(
  type: str,
  command_id: str,
  payload: dict[str, Any] | None = None,
  expected_status: str | None = None,
) -> dict[str, Any]:
  message: dict[str, Any] = {'type': type, 'command_id': command_id}
  if payload is not None:
    message['payload'] = payload
  if expected_status is not None:
    message['expected_status'] = expected_status
  return message


def is_status(message: dict[str, Any], status: str) -> bool:
  return bool(
    message['type'] == 'debate.status'
    and message['payload']['status'] == status
  )


def read_until(
  ws: WebSocketTestSession, predicate: Any, *, limit: int = 5000
) -> list[dict[str, Any]]:
  messages: list[dict[str, Any]] = []
  for _ in range(limit):
    messages.append(ws.receive_json())
    if predicate(messages[-1]):
      return messages
  raise AssertionError('expected message never arrived')


def exchange(
  ws: WebSocketTestSession,
  message: dict[str, Any],
  *,
  until: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
  """Send `message`; read until its ack and, with `until`, a
  `debate.status` with that status (in either order)."""
  ws.send_json(message)
  messages: list[dict[str, Any]] = []
  ack: dict[str, Any] | None = None
  reached = until is None
  for _ in range(5000):
    received = ws.receive_json()
    messages.append(received)
    if is_ack(received) and (
      received['payload']['command_id'] == message['command_id']
    ):
      ack = received
    if until is not None and is_status(received, until):
      reached = True
    if ack is not None and reached:
      return ack, messages
  raise AssertionError('expected ack or status never arrived')


def read_token(ws: WebSocketTestSession) -> list[dict[str, Any]]:
  return read_until(ws, lambda m: m['type'] == 'intervention.token')


def detail(client: TestClient, debate_id: str) -> dict[str, Any]:
  response = client.get(f'/api/debates/{debate_id}')
  assert response.status_code == 200, response.text
  return dict(response.json())


def party_turns(data: dict[str, Any]) -> list[dict[str, Any]]:
  return [i for i in data['interventions'] if i['speaker_id'] != MODERATOR]


def moderator_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
  return [i for i in data['interventions'] if i['speaker_id'] == MODERATOR]


def findings(data: dict[str, Any]) -> list[dict[str, Any]]:
  return [f for v in data['verifications'] for f in v['findings']]


def assert_transcript_consistent(data: dict[str, Any]) -> None:
  """Unique ids and sequences, in order; claims only from party turns,
  each claim once."""
  rows = data['interventions']
  ids = [i['id'] for i in rows]
  sequences = [i['sequence'] for i in rows]
  assert len(set(ids)) == len(ids)
  assert sequences == sorted(set(sequences))
  turns = {i['id'] for i in party_turns(data)}
  claim_ids = [f['claim_id'] for f in findings(data)]
  assert len(set(claim_ids)) == len(claim_ids)
  assert all(f['intervention_id'] in turns for f in findings(data))


def assert_seq_monotonic(
  cursor: int, messages: list[dict[str, Any]]
) -> list[int]:
  """Bus events after a snapshot: strictly increasing, past its cursor."""
  seqs = [
    m['seq']
    for m in messages
    if m['seq'] is not None and m['type'] != 'debate.snapshot'
  ]
  assert seqs == sorted(set(seqs))
  assert all(s > cursor for s in seqs)
  return seqs


def retrieval_hashes(settings: Settings, debate_id: str) -> list[str]:
  with sqlite3.connect(settings.database_path) as conn:
    rows = conn.execute(
      'SELECT agent_id, query_sha256 FROM retrieval_logs'
      ' WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ).fetchall()
  return [row[1] for row in rows if row[0] in PARTIES]


def sha256(text: str) -> str:
  return hashlib.sha256(text.encode()).hexdigest()


# Scenarios ----------------------------------------------------------------


def test_documentary_debate_runs_every_round_with_verification(
  client: TestClient,
) -> None:
  debate_id = documentary(client, rounds=2)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
    ack, messages = exchange(ws, command('start', 'c-start'), until='stopped')

  assert ack['type'] == 'command.accepted'
  assert_seq_monotonic(snapshot['seq'], messages)
  verified = [m['payload'] for m in messages if m['type'] == 'round.verified']
  assert [(v['round_number'], v['status']) for v in verified] == [
    (1, 'completed'),
    (2, 'completed'),
  ]
  data = detail(client, debate_id)
  assert data['debate']['status'] == 'stopped'
  assert data['verifications'] == verified
  turns = party_turns(data)
  assert {t['round_number'] for t in turns} == {1, 2}
  assert all(t['citations'] for t in turns)
  assert findings(data)
  assert_transcript_consistent(data)


def test_pause_mid_turn_then_resume_finishes_without_regenerating(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, parallel_openings=False, rounds=1)
  llm.hold_turns.set()

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_token(ws)
    ack, paused_messages = exchange(
      ws, command('pause', 'c-pause'), until='paused'
    )
    paused = detail(client, debate_id)
    calls_while_paused = len(llm.turn_requests())
    llm.hold_turns.clear()
    resumed_ack, resumed_messages = exchange(
      ws,
      command('resume', 'c-resume', expected_status='paused'),
      until='stopped',
    )

  assert ack['type'] == 'command.accepted'
  assert any(
    m['type'] == 'intervention.cancelled'
    and m['payload']['reason'] == 'moderator_pause'
    for m in paused_messages
  )
  assert (paused['debate']['status'], paused['debate']['status_reason']) == (
    'paused',
    'moderator_pause',
  )
  # The cut turn was never stored and its round stays open.
  assert paused['interventions'] == []
  assert [r['status'] for r in paused['rounds']] == ['running']
  assert calls_while_paused == 1
  assert resumed_ack['type'] == 'command.accepted'
  assert any(
    m['type'] == 'round.started' and m['payload'].get('resumed')
    for m in resumed_messages
  )
  data = detail(client, debate_id)
  # The helper stops the debate as the next round starts.
  assert [r['status'] for r in data['rounds']] == ['completed', 'cancelled']
  assert len(party_turns(data)) >= 2
  assert [v['status'] for v in data['verifications']] == ['completed']
  assert_transcript_consistent(data)
  assert [
    c[1:] for c in stored_commands(client_settings(client), debate_id)
  ] == [
    ('start', 'accepted', None),
    ('pause', 'accepted', None),
    ('resume', 'accepted', None),
  ]


def client_settings(client: TestClient) -> Settings:
  app = client.app
  assert hasattr(app, 'state')
  settings: Settings = app.state.settings
  return settings


def test_moderator_message_between_rounds_reaches_the_next_round(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, rounds=2)
  llm.hold_checks.set()
  text = '¿Qué coste tendría cada propuesta para las familias?'

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_until(
      ws,
      lambda m: (
        m['type'] == 'round.completed' and m['payload']['round_number'] == 1
      ),
    )
    # Round 1 is closed and its verification is waiting: between rounds.
    turns_before = len(llm.turn_requests())
    ack, messages = exchange(
      ws, command('moderator_message', 'm-1', {'text': text})
    )
    assert len(llm.turn_requests()) == turns_before
    llm.hold_checks.clear()
    read_until(ws, lambda m: is_status(m, 'stopped'))

  assert ack['type'] == 'command.accepted'
  assert not any(m['type'] == 'intervention.cancelled' for m in messages)
  data = detail(client, debate_id)
  [row] = moderator_rows(data)
  assert (row['kind'], row['content'], row['round_number']) == (
    'moderator',
    text,
    1,
  )
  round_one = [t for t in party_turns(data) if t['round_number'] == 1]
  round_two = [t for t in party_turns(data) if t['round_number'] == 2]
  assert round_one and round_two
  assert (
    max(t['sequence'] for t in round_one)
    < row['sequence']
    < min(t['sequence'] for t in round_two)
  )
  first_of_round_two = next(
    r for r in llm.turn_requests() if r.metadata['round_number'] == '2'
  )
  prompt = first_of_round_two.messages[-1].content
  assert 'Mensajes del moderador' in prompt
  assert text in prompt
  assert [v['status'] for v in data['verifications']] == [
    'completed',
    'completed',
  ]
  assert_transcript_consistent(data)


def test_directed_question_makes_the_addressed_party_speak_next(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, rounds=1)
  llm.hold_turns.set()

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    started = read_until(ws, lambda m: m['type'] == 'intervention.started')
    read_token(ws)
    speaking = started[-1]['payload']['party_id']
    [addressed] = [p for p in PARTIES if p != speaking]
    # Acked once the cut turn is closed and the message stored; the
    # relaunched turn is held again meanwhile.
    ack, messages = exchange(
      ws,
      command(
        'moderator_message',
        'm-1',
        {'text': '¿Lo financiaría con impuestos?', 'addressed_to': addressed},
      ),
    )
    llm.hold_turns.clear()
    messages += read_until(ws, lambda m: is_status(m, 'stopped'))

  assert ack['type'] == 'command.accepted'
  assert any(
    m['type'] == 'intervention.cancelled'
    and m['payload']['reason'] == 'moderator_message'
    for m in messages
  )
  data = detail(client, debate_id)
  rows = data['interventions']
  [row] = moderator_rows(data)
  assert row['addressed_to'] == [addressed]
  after = [r for r in rows if r['sequence'] > row['sequence']]
  assert after and after[0]['speaker_id'] == addressed
  # The cut turn was not stored: the message is the first row.
  assert rows[0] == row
  assert_transcript_consistent(data)


def test_topic_change_moves_the_retrieval_query_to_the_new_topic(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(
    client, parallel_openings=False, rounds=1, fact_check_enabled=False
  )
  llm.hold_turns.set()

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_token(ws)
    # A topic change never cuts the live turn: it is stored at once,
    # sequenced right after it (acked while the turn is still held).
    ack, messages = exchange(
      ws, command('change_topic', 't-1', {'topic': NEW_TOPIC})
    )
    llm.hold_turns.clear()
    messages += read_until(ws, lambda m: is_status(m, 'stopped'))

  assert ack['type'] == 'command.accepted'
  assert not any(m['type'] == 'intervention.cancelled' for m in messages)
  data = detail(client, debate_id)
  assert data['current_topic'] == NEW_TOPIC
  kinds = [(i['speaker_id'], i['kind']) for i in data['interventions']]
  assert len(kinds) >= 3
  assert kinds[1] == (MODERATOR, 'topic_change')
  # First turn: the question; every turn after the change: the new topic.
  hashes = retrieval_hashes(client_settings(client), debate_id)
  assert hashes[0] == sha256(QUESTION)
  assert len(hashes) >= 2
  assert hashes[1] == sha256(NEW_TOPIC)
  last_prompt = llm.turn_requests()[-1].messages[-1].content
  assert 'Tema actual del debate (fijado por el moderador)' in last_prompt
  assert NEW_TOPIC in last_prompt


def test_budget_exhaustion_then_set_budget_and_resume(
  tmp_path: Path, llm: ScenarioLLM
) -> None:
  settings = Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_price_usd_per_1k_tokens=Decimal('1'),
    embedding_backend='hashing',
  )
  with TestClient(create_app(settings)) as client:
    debate_id = create_debate(
      client,
      party_ids=PARTIES,
      rounds=2,
      # Room for the first documentary turns only.
      max_cost_eur='2',
    )
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json(command('start', 'c-start'))
      read_until(ws, lambda m: is_status(m, 'paused'))
      exhausted = detail(client, debate_id)
      committed = exhausted['costs']['committed_eur']
      low, _ = exchange(
        ws, command('set_budget', 'b-low', {'max_cost_eur': 0.0001})
      )
      raised, raised_messages = exchange(
        ws, command('set_budget', 'b-1', {'max_cost_eur': 50})
      )
      still = detail(client, debate_id)
      resumed, _ = exchange(
        ws,
        command('resume', 'r-1', expected_status='paused'),
        until='stopped',
      )
    data = detail(client, debate_id)

  assert exhausted['debate']['status_reason'] == 'budget_exhausted'
  # Some turns were paid for before the limit refused the next call.
  assert 0 < len(exhausted['interventions']) < 4
  assert float(committed) > 0
  assert low['payload']['code'] == 'budget_below_committed'
  assert raised['type'] == 'command.accepted'
  assert any(m['type'] == 'budget.updated' for m in raised_messages)
  # Raising the budget never resumes by itself.
  assert (still['debate']['status'], still['debate']['status_reason']) == (
    'paused',
    'budget_exhausted',
  )
  assert resumed['type'] == 'command.accepted'
  assert data['debate']['status'] == 'stopped'
  assert (
    data['interventions'][: len(exhausted['interventions'])]
    == (exhausted['interventions'])
  )
  assert len(data['interventions']) >= 4
  [change] = data['budget_changes']
  assert (change['previous_eur'], change['new_eur']) == ('2', '50')
  assert change['committed_eur'] == committed
  assert_transcript_consistent(data)


def awaiting(
  client: TestClient, llm: ScenarioLLM, debate_id: str
) -> dict[str, Any]:
  llm.fail_checks = True
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    exchange(ws, command('start', 'c-start'), until='awaiting_verification')
  llm.fail_checks = False
  data = detail(client, debate_id)
  assert data['debate']['status_reason'] == 'verification_failed'
  return data


def test_failed_verification_then_retry_keeps_claims_once(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, rounds=2)
  before = awaiting(client, llm, debate_id)
  turns_before = len(llm.turn_requests())

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
    retry = command(
      'retry_verification', 'v-1', expected_status='awaiting_verification'
    )
    ack, messages = exchange(ws, retry, until='stopped')
    replay, _ = exchange(ws, retry)
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    again = ws.receive_json()['payload']

  assert snapshot['payload']['debate']['status'] == 'awaiting_verification'
  assert ack['type'] == 'command.accepted'
  assert replay == ack
  assert_seq_monotonic(snapshot['seq'], messages)
  data = detail(client, debate_id)
  # Round 1 turns are kept as they were; only round 2 was generated.
  round_one = [t for t in party_turns(data) if t['round_number'] == 1]
  assert round_one == party_turns(before)
  assert len(llm.turn_requests()) - turns_before == len(
    [t for t in party_turns(data) if t['round_number'] == 2]
  )
  first, second = data['verifications']
  assert [a['status'] for a in first['attempts']] == ['failed', 'completed']
  assert (first['status'], second['status']) == ('completed', 'completed')
  assert_transcript_consistent(data)
  # The snapshot rebuilds the same verifications and claims.
  assert again['verifications'] == data['verifications']
  assert again['interventions'] == data['interventions']
  assert [c[1:] for c in stored_commands(client_settings(client), debate_id)][
    -1
  ] == ('retry_verification', 'accepted', None)


def test_failed_verification_then_skip_continues_unverified(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, rounds=2)
  awaiting(client, llm, debate_id)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ack, _ = exchange(
      ws,
      command(
        'skip_verification', 'v-1', expected_status='awaiting_verification'
      ),
      until='stopped',
    )

  assert ack['type'] == 'command.accepted'
  data = detail(client, debate_id)
  # The debate may already be in a third round when the stop lands.
  first, second, *_ = data['verifications']
  assert (first['status'], first['findings']) == ('skipped', [])
  assert second['status'] == 'completed'
  assert_transcript_consistent(data)


def test_reconnect_mid_debate_rebuilds_the_state_from_the_snapshot(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, rounds=1)
  llm.hold_turns.set()

  with client.websocket_connect(f'/ws/debates/{debate_id}') as first:
    first.receive_json()
    first.send_json(command('start', 'c-start'))
    read_token(first)
    ack, seen = exchange(
      first, command('moderator_message', 'm-1', {'text': '¿Y los plazos?'})
    )
    # The relaunched turn is live (held after its first word).
    seen += read_token(first)
  last_seen = max(m['seq'] for m in seen if m['seq'] is not None)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as second:
    snapshot = second.receive_json()
    llm.hold_turns.clear()
    messages = read_until(second, lambda m: is_status(m, 'stopped'))

  assert ack['type'] == 'command.accepted'
  payload = snapshot['payload']
  assert snapshot['seq'] >= last_seen
  assert [i['speaker_id'] for i in payload['interventions']] == [MODERATOR]
  live = payload['live_intervention']
  assert live is not None and live['text']
  assert_seq_monotonic(snapshot['seq'], messages)
  # Snapshot rows plus live completions: every row once, in order.
  completed = [
    m['payload']['intervention']
    for m in messages
    if m['type'] == 'intervention.completed'
  ]
  rebuilt = payload['interventions'] + completed
  data = detail(client, debate_id)
  assert [i['id'] for i in rebuilt] == [i['id'] for i in data['interventions']]
  assert len(moderator_rows(data)) == 1
  # The live turn's stream continues past the snapshot's partial text.
  tokens = ''.join(
    m['payload']['text']
    for m in messages
    if m['type'] == 'intervention.token'
    and m['intervention_id'] == live['intervention_id']
  )
  [live_row] = [i for i in completed if i['id'] == live['intervention_id']]
  assert live['text'] + tokens == live_row['content']
  assert_transcript_consistent(data)


def test_duplicate_command_ids_are_applied_once(
  client: TestClient, llm: ScenarioLLM
) -> None:
  debate_id = documentary(client, rounds=1)
  llm.hold_turns.set()
  message = command('moderator_message', 'm-dup', {'text': '¿Y el coste?'})
  budget = command('set_budget', 'b-dup', {'max_cost_eur': 3})

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_token(ws)
    # Sent back to back: the service lock orders them, dedupe replays.
    for item in (message, message, budget, budget):
      ws.send_json(item)
    acks: list[dict[str, Any]] = []
    while len(acks) < 4:
      received = ws.receive_json()
      if is_ack(received) and received['payload']['command_id'] != ('c-start'):
        acks.append(received)
    llm.hold_turns.clear()
    read_until(ws, lambda m: is_status(m, 'stopped'))
    replay, _ = exchange(ws, message)

  by_id: dict[str, list[dict[str, Any]]] = {}
  for item in acks:
    by_id.setdefault(item['payload']['command_id'], []).append(item)
  assert {k: len(v) for k, v in by_id.items()} == {'m-dup': 2, 'b-dup': 2}
  for answers in by_id.values():
    assert answers[0] == answers[1]
    assert answers[0]['type'] == 'command.accepted'
  assert replay == by_id['m-dup'][0]
  data = detail(client, debate_id)
  assert len(moderator_rows(data)) == 1
  assert len(data['budget_changes']) == 1
  assert data['debate']['config']['max_cost_eur'] == '3'
  rows = stored_commands(client_settings(client), debate_id)
  assert [r[0] for r in rows] == ['c-start', 'm-dup', 'b-dup']
  assert_transcript_consistent(data)


def test_a_restart_never_resumes_a_paused_debate(
  settings: Settings, llm: ScenarioLLM
) -> None:
  llm.hold_turns.set()
  with TestClient(create_app(settings)) as first:
    debate_id = documentary(first, rounds=1)
    with first.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json(command('start', 'c-start'))
      read_token(ws)
      exchange(ws, command('pause', 'c-pause'), until='paused')
  llm.hold_turns.clear()
  # As if the process had died while cancelling the turn.
  with sqlite3.connect(settings.database_path) as conn:
    conn.execute(
      "UPDATE debates SET status = 'pausing' WHERE id = ?", (debate_id,)
    )
  calls = len(llm.turn_requests())

  with TestClient(create_app(settings)) as second:
    recovered = detail(second, debate_id)
    with second.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      snapshot = ws.receive_json()['payload']
      time.sleep(0.2)
      assert len(llm.turn_requests()) == calls
      still = detail(second, debate_id)
      ack, _ = exchange(ws, command('resume', 'r-1'), until='stopped')
    data = detail(second, debate_id)

  assert (
    recovered['debate']['status'],
    recovered['debate']['status_reason'],
  ) == ('paused', 'moderator_pause')
  assert snapshot['debate']['status'] == 'paused'
  assert still['debate']['status'] == 'paused'
  assert still['interventions'] == []
  assert ack['type'] == 'command.accepted'
  assert data['debate']['status'] == 'stopped'
  assert len(party_turns(data)) == 2
  assert_transcript_consistent(data)
