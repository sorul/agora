"""Phase 4.1 reliability end to end: the real app, REST and the debate
WebSocket, with the Phase 4 scripted `FakeLLM` harness, the hashing
embedder, Qdrant local mode and SQLite under `tmp_path` (no network, no
paid calls).

`ReliabilityLLM` extends `ScenarioLLM` with scripted `contradicted`
verdicts (so own claims become correctable) and an optional rewrite of
each turn's raw output (unusual wording, an invalid metadata block, a
legacy inline marker). A crash is simulated by snapshotting the data
directory while a write transaction is held open (the snapshot only sees
committed state, as a process that died at that point would leave it)
and starting a second app on the copy.
"""

import asyncio
import json
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.llm.fake_responder import RECTIFICATION_SENTENCE
from agora.llm.ports import LLMRequest
from agora.shared.types import utc_now
from tests.api.test_documentary_debates import PROGRAMS
from tests.api.test_moderator_commands import stored_commands
from tests.integration.test_phase4_moderation import (
  HOLD_LIMIT_SECONDS,
  PARTIES,
  ScenarioLLM,
  assert_transcript_consistent,
  command,
  detail,
  documentary,
  exchange,
  findings,
  is_status,
  moderator_rows,
  party_turns,
  read_token,
  read_until,
)

SENTINEL = '⟦METADATOS⟧'
# Visible correction wording no lexicon would recognize.
UNUSUAL = 'Aquello que sostuve no aguanta el contraste; lo retiro sin rodeos.'
UNANSWERABLE = (
  'La pregunta no se puede programar: con los límites actuales del debate '
  '(rondas e intervenciones por ronda) el partido destinatario ya no tiene '
  'ningún turno posible.'
)
INTERRUPTED = (
  'El servidor se reinició antes de confirmar el comando; revisa el estado '
  'del debate.'
)
PROGRAM = PROGRAMS['programa_a.txt'][1]
INSERT_CORRECTION = 'INSERT INTO intervention_corrections'
# `SqliteModeratorCommandRepository.save`, which settles a pending row.
SETTLE_COMMAND = 'INSERT INTO moderator_commands'
SETTLE_CONFLICT = 'ON CONFLICT (debate_id, command_id) DO UPDATE'
_CLAIM_REF = re.compile(r'<afirmacion ref="(A\d+)"')
_REF = re.compile(r'V-[0-9a-f]{6,64}')
# What must never reach the audience.
LEAKS = ('⟦', '⟧', 'METADATOS', 'V-', 'RECTIFICO', 'correcciones')

Rewrite = Callable[[LLMRequest, str], str]


class ReliabilityLLM(ScenarioLLM):
  """`ScenarioLLM` whose fact-checker answers `contradicted` for every
  claim of the rounds in `contradict`, and whose turns pass through
  `rewrite(request, raw_output)` when it is set."""

  def __init__(self) -> None:
    super().__init__()
    self.contradict: set[int] = set()
    self.rewrite: Rewrite | None = None
    default = self._responder
    assert default is not None
    counter = iter(range(10_000))

    def respond(request: LLMRequest) -> str:
      purpose = request.metadata.get('purpose')
      round_number = int(request.metadata.get('round_number', '0'))
      if purpose == 'claim_extraction' and round_number in self.contradict:
        # Factual claims restating a program, so evidence is retrieved.
        data = json.loads(default(request))
        for claim in data['claims']:
          claim.update(
            kind='factual',
            text=f'{PROGRAM} ({next(counter)})',
            target_party_id=None,
          )
        return json.dumps(data, ensure_ascii=False)
      if purpose == 'fact_check' and round_number in self.contradict:
        refs = _CLAIM_REF.findall(request.messages[-1].content)
        return json.dumps(
          {
            'verdicts': [
              {
                'claim_ref': ref,
                'status': 'contradicted',
                'explanation': 'El fragmento [E1] dice lo contrario.',
                'uncertainty': 'low',
                'evidence': [{'marker': 'E1', 'relation': 'contradicts'}],
              }
              for ref in refs
            ]
          }
        )
      raw = default(request)
      if purpose == 'intervention' and self.rewrite is not None:
        return self.rewrite(request, raw)
      return raw

    self._responder = respond
    # Three-character chunks split the sentinel and markers across
    # deltas.
    self._chunk_chars = 3


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    embedding_backend='hashing',
    retrieval_min_score=0.05,
  )


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> Iterator[ReliabilityLLM]:
  fake = ReliabilityLLM()
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: fake)
  yield fake
  # Never leave a held stream behind for the app's shutdown.
  fake.hold_turns.clear()
  fake.hold_checks.clear()


@pytest.fixture
def client(settings: Settings, llm: ReliabilityLLM) -> Iterator[TestClient]:
  with TestClient(create_app(settings)) as test_client:
    yield test_client


# Helpers ------------------------------------------------------------------


def run_to(
  client: TestClient, debate_id: str, status: str = 'finished'
) -> list[dict[str, Any]]:
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    _, messages = exchange(ws, command('start', 'c-start'), until=status)
  return messages


def snapshot_of(client: TestClient, debate_id: str) -> dict[str, Any]:
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()
  assert snapshot['type'] == 'debate.snapshot'
  return dict(snapshot['payload'])


def tokens_by_intervention(messages: list[dict[str, Any]]) -> dict[str, str]:
  joined: dict[str, str] = {}
  for m in messages:
    if m['type'] == 'intervention.token':
      key = m['intervention_id']
      joined[key] = joined.get(key, '') + m['payload']['text']
  return joined


def of_type(messages: list[dict[str, Any]], type: str) -> list[Any]:
  return [m['payload'] for m in messages if m['type'] == type]


def round_one_contradicted(data: dict[str, Any]) -> list[dict[str, Any]]:
  found = [
    f
    for f in findings(data)
    if f['round_number'] == 1 and f['status'] == 'contradicted'
  ]
  assert found
  return found


def assert_no_leaks(
  data: dict[str, Any],
  snapshot: dict[str, Any],
  messages: list[dict[str, Any]],
) -> None:
  """Streamed tokens equal the persisted content, and nothing of the
  correction protocol is visible anywhere the audience reads text."""
  turns = party_turns(data)
  streamed = tokens_by_intervention(messages)
  completed = [
    p['intervention']['content']
    for p in of_type(messages, 'intervention.completed')
  ]
  for turn in turns:
    assert streamed[turn['id']] == turn['content']
  texts = [
    *streamed.values(),
    *completed,
    *(i['content'] for i in data['interventions']),
    *(i['content'] for i in snapshot['interventions']),
  ]
  for text in texts:
    for leak in LEAKS:
      assert leak not in text, (leak, text)
  assert snapshot['interventions'] == data['interventions']


def open_contradictions(data: dict[str, Any]) -> None:
  for finding in round_one_contradicted(data):
    assert finding['resolution'] == 'open'
  for turn in party_turns(data):
    assert turn['corrections'] == []


# 4. Structured corrections ------------------------------------------------


def unusual_wording(request: LLMRequest, raw: str) -> str:
  return raw.replace(RECTIFICATION_SENTENCE, UNUSUAL)


def test_a_structured_correction_resolves_the_claim_without_leaking(
  client: TestClient, llm: ReliabilityLLM
) -> None:
  llm.contradict = {1}
  llm.rewrite = unusual_wording
  debate_id = documentary(client, rounds=2)

  messages = run_to(client, debate_id)

  data = detail(client, debate_id)
  snapshot = snapshot_of(client, debate_id)
  by_id = {t['id']: t for t in party_turns(data)}
  resolved = {p['claim_id']: p for p in of_type(messages, 'claim.resolved')}
  recorded = of_type(messages, 'correction.recorded')
  for finding in round_one_contradicted(data):
    assert finding['resolution'] == 'corrected'
    author = by_id[finding['resolved_by_intervention_id']]
    assert author['speaker_id'] == finding['speaker_id']
    assert author['round_number'] == 2
    assert UNUSUAL in author['content']
    [link] = [
      c for c in author['corrections'] if c['claim_id'] == finding['claim_id']
    ]
    assert (link['ref'], link['kind']) == (finding['ref'], 'corrected')
    assert resolved[finding['claim_id']]['resolution'] == 'corrected'
    assert {
      'intervention_id': author['id'],
      'claim_id': finding['claim_id'],
      'ref': finding['ref'],
      'kind': 'corrected',
    } in recorded
  assert len(recorded) == len(round_one_contradicted(data))
  assert_no_leaks(data, snapshot, messages)
  assert_transcript_consistent(data)


def invalid_block(request: LLMRequest, raw: str) -> str:
  visible, sentinel, _ = raw.partition(SENTINEL)
  if not sentinel:
    return raw
  # Truncated JSON: schema validation refuses it.
  return f'{visible}{SENTINEL}{{"correcciones":[{{"ref":"V-'


def test_an_invalid_block_resolves_nothing_and_keeps_the_text(
  client: TestClient, llm: ReliabilityLLM
) -> None:
  llm.contradict = {1}
  llm.rewrite = invalid_block
  debate_id = documentary(client, rounds=2)

  messages = run_to(client, debate_id)

  data = detail(client, debate_id)
  open_contradictions(data)
  assert of_type(messages, 'claim.resolved') == []
  assert of_type(messages, 'correction.recorded') == []
  rectifying = [
    t for t in party_turns(data) if RECTIFICATION_SENTENCE in t['content']
  ]
  assert rectifying
  for turn in rectifying:
    assert turn['content'].startswith(RECTIFICATION_SENTENCE)
  assert_no_leaks(data, snapshot_of(client, debate_id), messages)


def legacy_marker(request: LLMRequest, raw: str) -> str:
  visible, sentinel, _ = raw.partition(SENTINEL)
  if not sentinel:
    return raw
  [ref, *_] = _REF.findall(request.messages[-1].content)
  return f'[RECTIFICO {ref}] {visible.strip()}'


def test_a_legacy_inline_marker_is_filtered_and_resolves_nothing(
  client: TestClient, llm: ReliabilityLLM
) -> None:
  llm.contradict = {1}
  llm.rewrite = legacy_marker
  debate_id = documentary(client, rounds=2)

  messages = run_to(client, debate_id)

  data = detail(client, debate_id)
  open_contradictions(data)
  assert of_type(messages, 'claim.resolved') == []
  assert of_type(messages, 'correction.recorded') == []
  rectifying = [
    t for t in party_turns(data) if RECTIFICATION_SENTENCE in t['content']
  ]
  assert rectifying
  for turn in rectifying:
    assert turn['content'].startswith(RECTIFICATION_SENTENCE)
  assert_no_leaks(data, snapshot_of(client, debate_id), messages)


# 1. Atomic persistence ----------------------------------------------------


class HeldStatement:
  """Holds the first statement starting with `prefix`, containing
  `contains` and matching `when(parameters)`, inside its open
  transaction: until `release` is set, then it runs; without `release`,
  forever. `hit` is a `threading.Event` for the test thread."""

  def __init__(
    self,
    prefix: str,
    *,
    contains: str = '',
    when: Callable[[Any], bool] = lambda parameters: True,
    release: threading.Event | None = None,
  ) -> None:
    self.prefix = prefix
    self.contains = contains
    self.when = when
    self.release = release
    self.hit = threading.Event()
    self.parameters: Any = None

  def matches(self, sql: str, parameters: Any) -> bool:
    return (
      not self.hit.is_set()
      and sql.lstrip().startswith(self.prefix)
      and self.contains in sql
      and self.when(parameters)
    )


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[HeldStatement]]:
  installed: list[HeldStatement] = []
  original = aiosqlite.Connection.execute

  async def hold_then_run(
    hold: HeldStatement,
    conn: aiosqlite.Connection,
    sql: str,
    parameters: Any,
  ) -> Any:
    deadline = time.monotonic() + HOLD_LIMIT_SECONDS
    while time.monotonic() < deadline:
      if hold.release is not None and hold.release.is_set():
        return await original(conn, sql, parameters)
      await asyncio.sleep(0.005)
    raise TimeoutError('held statement never released')

  def execute(
    self: aiosqlite.Connection, sql: str, parameters: Any = None
  ) -> Any:
    for hold in installed:
      if hold.matches(sql, parameters):
        hold.parameters = parameters
        hold.hit.set()
        return hold_then_run(hold, self, sql, parameters)
    return original(self, sql, parameters)

  monkeypatch.setattr(aiosqlite.Connection, 'execute', execute)
  yield installed
  for hold in installed:
    if hold.release is not None:
      hold.release.set()


def crash_copy(settings: Settings, target: Path) -> Settings:
  """The data directory as a process that died now would leave it: the
  SQLite databases through the backup API (committed state only), the
  rest copied as is."""
  source = settings.data_dir
  shutil.copytree(
    source,
    target,
    ignore=shutil.ignore_patterns('*.db', '*.db-wal', '*.db-shm', '.lock'),
  )
  for path in (settings.database_path, settings.checkpoints_path):
    with (
      sqlite3.connect(path) as live,
      sqlite3.connect(target / path.name) as copy,
    ):
      live.backup(copy)
  return Settings(
    _env_file=None,
    data_dir=target,
    embedding_backend='hashing',
    retrieval_min_score=0.05,
  )


def test_a_crash_between_a_turn_and_its_corrections_recovers_consistently(
  settings: Settings,
  llm: ReliabilityLLM,
  held: list[HeldStatement],
  tmp_path: Path,
) -> None:
  llm.contradict = {1}
  hold = HeldStatement(INSERT_CORRECTION)
  held.append(hold)
  with TestClient(create_app(settings)) as first:
    debate_id = documentary(first, rounds=2)
    with first.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json(command('start', 'c-start'))
      # The rectifying turn's transaction is open, its intervention row
      # already inserted, its first correction row not yet written.
      assert hold.hit.wait(60)
      crashed = crash_copy(settings, tmp_path / 'crashed')
  # `intervention_corrections` (debate, intervention, claim, …).
  lost_turn = hold.parameters[1]

  with TestClient(create_app(crashed)) as second:
    recovered = detail(second, debate_id)
    with second.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ack, messages = exchange(
        ws,
        command('resume', 'r-1', expected_status='interrupted'),
        until='finished',
      )
    data = detail(second, debate_id)

  # No intervention without its corrections: the cut turn is not there
  # and nothing is resolved yet.
  assert (
    recovered['debate']['status'],
    recovered['debate']['status_reason'],
  ) == ('interrupted', 'server_crash')
  assert lost_turn not in {i['id'] for i in recovered['interventions']}
  open_contradictions(recovered)
  assert ack['type'] == 'command.accepted'
  # Resumed explicitly: every claim corrected once, by its own speaker.
  assert data['debate']['status'] == 'finished'
  by_id = {t['id']: t for t in party_turns(data)}
  claims = round_one_contradicted(data)
  links = [
    (t['id'], c['claim_id'])
    for t in party_turns(data)
    for c in t['corrections']
  ]
  assert len(links) == len(set(links))
  assert sorted(c for _, c in links) == sorted(f['claim_id'] for f in claims)
  for finding in claims:
    assert finding['resolution'] == 'corrected'
    author = by_id[finding['resolved_by_intervention_id']]
    assert author['speaker_id'] == finding['speaker_id']
  recorded = of_type(messages, 'correction.recorded')
  assert len(recorded) == len(claims)
  assert_transcript_consistent(data)


# 2. Durable commands ------------------------------------------------------


def wait_for_status(
  client: TestClient, debate_id: str, status: str
) -> dict[str, Any]:
  deadline = time.monotonic() + HOLD_LIMIT_SECONDS
  while time.monotonic() < deadline:
    data = detail(client, debate_id)
    if data['debate']['status'] == status:
      return data
    time.sleep(0.01)
  raise AssertionError(f'debate never reached {status}')


def test_a_command_sent_before_a_disconnect_replays_its_stored_result(
  client: TestClient,
  llm: ReliabilityLLM,
  settings: Settings,
  held: list[HeldStatement],
) -> None:
  debate_id = documentary(client, rounds=1)
  llm.hold_turns.set()
  stop = command('stop', 's-1')
  # The stop's settle write (pending row → accepted) waits until the
  # client is gone, so its ack can never reach it.
  settle = HeldStatement(
    SETTLE_COMMAND,
    contains=SETTLE_CONFLICT,
    when=lambda parameters: 's-1' in parameters,
    release=threading.Event(),
  )
  held.append(settle)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_token(ws)
    ws.send_json(stop)
    assert settle.hit.wait(HOLD_LIMIT_SECONDS)
    in_flight = stored_commands(settings, debate_id)
  # Gone before the ack: the command still runs to its stored result.
  assert settle.release is not None
  settle.release.set()
  stopped = wait_for_status(client, debate_id, 'stopped')
  llm.hold_turns.clear()

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    replay, replay_messages = exchange(ws, stop)
    again, _ = exchange(ws, stop)
    fresh, _ = exchange(ws, command('stop', 's-2'))

  assert ('s-1', 'stop', 'pending', None) in in_flight
  assert stopped['debate']['status_reason'] == 'moderator_stop'
  assert replay['type'] == 'command.accepted'
  assert replay['payload'] == {'command_id': 's-1', 'type': 'stop'}
  assert again == replay
  # Replayed, not applied again: no new status change.
  assert not any(is_status(m, 'stopped') for m in replay_messages)
  # A second, new stop is refused: the debate is already stopped.
  assert fresh['type'] == 'command.rejected'
  assert [r for r in stored_commands(settings, debate_id) if r[0] == 's-1'] == [
    ('s-1', 'stop', 'accepted', None)
  ]
  assert detail(client, debate_id)['debate'] == stopped['debate']


def insert_pending(
  settings: Settings,
  debate_id: str,
  command_id: str,
  type: str,
  observed: str,
) -> None:
  now = utc_now().isoformat()
  with sqlite3.connect(settings.database_path) as conn:
    conn.execute(
      'INSERT INTO moderator_commands (debate_id, command_id, type,'
      ' payload, status, code, message, created_at, settled_at,'
      " observed_status) VALUES (?, ?, ?, '{}', 'pending', NULL, NULL,"
      ' ?, ?, ?)',
      (debate_id, command_id, type, now, now, observed),
    )


def test_a_restart_settles_leftover_pending_commands(
  settings: Settings, llm: ReliabilityLLM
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
  # As if the process had died after recording these two commands
  # `pending` and before settling them.
  insert_pending(settings, debate_id, 'p-lost', 'pause', 'running')
  insert_pending(settings, debate_id, 'r-lost', 'resume', 'paused')

  with TestClient(create_app(settings)) as second:
    settled = stored_commands(settings, debate_id)
    with second.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      paused, _ = exchange(ws, command('pause', 'p-lost'))
      resumed, _ = exchange(ws, command('resume', 'r-lost'))
      still = detail(second, debate_id)
      fresh, _ = exchange(ws, command('resume', 'r-2'), until='finished')
    data = detail(second, debate_id)

  rows = {r[0]: r[1:] for r in settled}
  # The persisted state decides: the debate is paused, so the pause took
  # effect; the resume never did.
  assert rows['p-lost'] == ('pause', 'accepted', None)
  assert rows['r-lost'] == ('resume', 'rejected', 'command_interrupted')
  assert 'pending' not in {r[2] for r in settled}
  # Duplicates replay the settled result without applying anything.
  assert paused['type'] == 'command.accepted'
  assert resumed['type'] == 'command.rejected'
  assert resumed['payload'] == {
    'command_id': 'r-lost',
    'type': 'resume',
    'code': 'command_interrupted',
    'message': INTERRUPTED,
  }
  assert still['debate']['status'] == 'paused'
  assert fresh['type'] == 'command.accepted'
  assert data['debate']['status'] == 'finished'
  assert_transcript_consistent(data)


# 3. Directed questions ----------------------------------------------------


def ask(
  ws: WebSocketTestSession, command_id: str, addressed: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
  return exchange(
    ws,
    command(
      'moderator_message',
      command_id,
      {'text': '¿Cómo lo financiaría?', 'addressed_to': addressed},
    ),
  )


def start_held(
  ws: WebSocketTestSession, llm: ReliabilityLLM
) -> tuple[str, list[dict[str, Any]]]:
  """Start with turns held; the party not speaking first."""
  llm.hold_turns.set()
  ws.receive_json()
  ws.send_json(command('start', 'c-start'))
  started = read_until(ws, lambda m: m['type'] == 'intervention.started')
  speaking = started[-1]['payload']['party_id']
  started += read_token(ws)
  [other] = [p for p in PARTIES if p != speaking]
  return other, started


def test_a_directed_question_is_answered_and_announced(
  client: TestClient, llm: ReliabilityLLM
) -> None:
  debate_id = documentary(client, rounds=1)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    addressed, messages = start_held(ws, llm)
    ack, asked = ask(ws, 'q-1', addressed)
    llm.hold_turns.clear()
    messages += asked + read_until(ws, lambda m: is_status(m, 'finished'))

  data = detail(client, debate_id)
  snapshot = snapshot_of(client, debate_id)
  assert ack['type'] == 'command.accepted'
  [question] = data['directed_questions']
  [row] = moderator_rows(data)
  answer = next(t for t in party_turns(data) if t['sequence'] > row['sequence'])
  assert answer['speaker_id'] == addressed
  assert question['moderator_intervention_id'] == row['id']
  assert (question['target_party'], question['status']) == (
    addressed,
    'answered',
  )
  assert question['response_intervention_id'] == answer['id']
  assert question['reason'] is None and question['resolved_at']
  updates = of_type(messages, 'question.updated')
  assert [(u['id'], u['status']) for u in updates] == [
    (question['id'], 'pending'),
    (question['id'], 'answered'),
  ]
  assert updates[-1] == question
  assert snapshot['directed_questions'] == data['directed_questions']


def test_a_question_beyond_the_remaining_turns_is_refused(
  client: TestClient, llm: ReliabilityLLM
) -> None:
  # A single round of two turns: at most two turns for the addressed
  # party (its per-round cap), so a third question to it cannot fit.
  debate_id = documentary(client, rounds=1)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    addressed, _ = start_held(ws, llm)
    first, _ = ask(ws, 'q-1', addressed)
    second, _ = ask(ws, 'q-2', addressed)
    third, _ = ask(ws, 'q-3', addressed)
    before = detail(client, debate_id)
    llm.hold_turns.clear()
    read_until(ws, lambda m: is_status(m, 'finished'))

  assert (first['type'], second['type']) == (
    'command.accepted',
    'command.accepted',
  )
  assert third['type'] == 'command.rejected'
  assert third['payload'] == {
    'command_id': 'q-3',
    'type': 'moderator_message',
    'code': 'question_unanswerable',
    'message': UNANSWERABLE,
  }
  # Nothing stored for the refused question.
  assert len(moderator_rows(before)) == 2
  assert len(before['directed_questions']) == 2
  data = detail(client, debate_id)
  assert len(moderator_rows(data)) == 2
  questions = data['directed_questions']
  # Accepted questions always fit: both are answered, by distinct turns.
  assert [q['status'] for q in questions] == ['answered', 'answered']
  responses = {q['response_intervention_id'] for q in questions}
  assert len(responses) == 2
  by_id = {t['id']: t for t in party_turns(data)}
  assert {by_id[r]['speaker_id'] for r in responses} == {addressed}
  assert_transcript_consistent(data)


def test_a_pending_question_survives_pause_resume_and_restart(
  settings: Settings, llm: ReliabilityLLM
) -> None:
  with TestClient(create_app(settings)) as first:
    debate_id = documentary(first, rounds=1)
    with first.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      addressed, _ = start_held(ws, llm)
      ask(ws, 'q-1', addressed)
      exchange(ws, command('pause', 'p-1'), until='paused')
      paused = detail(first, debate_id)
      exchange(ws, command('resume', 'r-1'), until='running')
      read_token(ws)
      exchange(ws, command('pause', 'p-2'), until='paused')
      repaused = detail(first, debate_id)
  llm.hold_turns.clear()

  with TestClient(create_app(settings)) as second:
    restarted = detail(second, debate_id)
    snapshot = snapshot_of(second, debate_id)
    with second.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      exchange(ws, command('resume', 'r-2'), until='finished')
    data = detail(second, debate_id)

  for state in (paused, repaused, restarted):
    [question] = state['directed_questions']
    assert question['status'] == 'pending'
    assert question['response_intervention_id'] is None
  assert snapshot['directed_questions'] == restarted['directed_questions']
  [question] = data['directed_questions']
  [row] = moderator_rows(data)
  answer = next(t for t in party_turns(data) if t['sequence'] > row['sequence'])
  assert (question['status'], question['response_intervention_id']) == (
    'answered',
    answer['id'],
  )
  assert answer['speaker_id'] == addressed
  assert_transcript_consistent(data)


def is_cancelled_question(message: dict[str, Any]) -> bool:
  return bool(
    message['type'] == 'question.updated'
    and message['payload']['status'] == 'cancelled'
  )


def test_stopping_cancels_a_pending_question(
  client: TestClient, llm: ReliabilityLLM
) -> None:
  debate_id = documentary(client, rounds=1)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    addressed, _ = start_held(ws, llm)
    ask(ws, 'q-1', addressed)
    ack, messages = exchange(ws, command('stop', 's-1'), until='stopped')
    if not any(map(is_cancelled_question, messages)):
      messages += read_until(ws, is_cancelled_question)

  data = detail(client, debate_id)
  assert ack['type'] == 'command.accepted'
  [question] = data['directed_questions']
  assert (question['status'], question['reason']) == (
    'cancelled',
    'debate_stopped',
  )
  assert question['response_intervention_id'] is None
  [update] = [
    p for p in of_type(messages, 'question.updated') if p['status'] != 'pending'
  ]
  assert update == question
  # Announced after the terminal status.
  kinds = [m['type'] for m in messages]
  stopped_at = next(
    i for i, m in enumerate(messages) if is_status(m, 'stopped')
  )
  assert kinds.index('question.updated', stopped_at) > stopped_at
