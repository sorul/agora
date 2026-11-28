"""Phase 5 end to end: the real app, REST and the debate WebSocket with a
scripted `FakeLLM`, the hashing embedder, Qdrant local mode and SQLite
under `tmp_path` (no network, no paid calls).

- One documentary debate exercises every Phase 5 feature in order:
  parallel openings, direct challenges, a reply request, a hybrid
  coordinator tie broken by the model, memory summaries used by later
  turns, repetition flags and fact-check verdicts. The diagnostic trace
  reconstructs the sequence and the diagnostics endpoint agrees with the
  cost ledger.
- A database written before Phase 5 (migration 17) upgrades, keeps its
  history readable over REST, and its paused debate resumes from a
  checkpoint without the Phase 5 coordinator fields.
- No call ever reaches the real provider adapter.
"""

import json
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.llm.fake import FakeLLM
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.litellm_client import LiteLLMClient
from agora.llm.ports import LLMRequest
from agora.orchestration.prompts import SUMMARY_TITLE
from agora.persistence.sqlite.migrations import MIGRATIONS
from agora.personas.seed import load_personas
from tests.api.helpers import PARTY_IDS, create_debate, read_until, run_rounds
from tests.integration.test_phase4_moderation import (
  PARTIES,
  command,
  detail,
  documentary,
  exchange,
  findings,
  is_status,
  moderator_rows,
  party_turns,
)
from tests.integration.test_phase41_reliability import ReliabilityLLM

A, B, C, D = PARTY_IDS[:4]
ACRONYMS = {p.party.id: p.party.acronym for p in load_personas()}
ASK = f'@{ACRONYMS[B]} ¿cómo financiaría usted la ampliación del metro?'
REPLY_REQUEST = (
  f'Pido la palabra para replicar a @{ACRONYMS[A]} sobre el metro.'
)
OPENING_QUESTION = (
  f'Pregunto a @{ACRONYMS[A]}: ¿quién pagará esa ampliación del metro?'
)
PRE_PHASE5_VERSION = 17
# Phase 5 additions over migration 17: new tables and one column.
PHASE5_TABLES = (
  'claim_extraction_cache',
  'repetition_flags',
  'memory_summaries',
  'challenges',
  'debate_trace_events',
)
# Coordinator / decision fields a pre-Phase-5 checkpoint never had.
PHASE5_STATE_KEYS = frozenset(
  {
    'challenges',
    'challenge_tracking',
    'max_pair_exchanges',
    'exchange_pair',
    'exchange_count',
    'reply_requests_used',
    'llm_calls',
    'repetition_flagged',
    'circular_pairs',
    'note',
  }
)


@pytest.fixture(autouse=True)
def _fake_backend_only(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
  """Any call into the real provider adapter fails the test."""

  def refuse(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError('the litellm adapter must never be used')

  for name in ('__init__', 'complete', 'stream'):
    monkeypatch.setattr(LiteLLMClient, name, refuse)
  yield


def base_settings(tmp_path: Path, **overrides: Any) -> Settings:
  values: dict[str, Any] = {
    'data_dir': tmp_path / 'data',
    'embedding_backend': 'hashing',
    'retrieval_min_score': 0.05,
    **overrides,
  }
  return Settings(_env_file=None, **values)


def database(client: TestClient) -> Path:
  settings: Settings = client.app.state.settings  # type: ignore[attr-defined]
  return settings.database_path


def trace(client: TestClient, debate_id: str) -> list[dict[str, Any]]:
  with sqlite3.connect(database(client)) as conn:
    rows = conn.execute(
      'SELECT kind, round_number, intervention_id, agent_id, payload'
      ' FROM debate_trace_events WHERE debate_id = ? ORDER BY id',
      (debate_id,),
    ).fetchall()
  return [
    {
      'kind': kind,
      'round_number': number,
      'intervention_id': intervention,
      'agent_id': agent,
      'payload': json.loads(payload),
    }
    for kind, number, intervention, agent, payload in rows
  ]


# 1. Every Phase 5 feature in one documentary debate ------------------------


# Distinct arguments, so no party repeats itself unless scripted to.
ARGUMENTS = (
  'hay que reforzar las cercanías con trenes cada diez minutos.',
  'un abono único y barato atraería a los jóvenes al autobús.',
  'los carriles exclusivos hacen fiables los horarios de los autobuses.',
  'la vivienda junto a las estaciones reduce los viajes largos en coche.',
  'las zonas rurales necesitan transporte a demanda subvencionado.',
  'medir la puntualidad en público obliga a mejorar el servicio.',
  'las bicicletas compartidas completan el último tramo del trayecto.',
  'electrificar la flota municipal abarata el mantenimiento.',
  'coordinar horarios entre comunidades evita esperas en los transbordos.',
)


class Scenario:
  """Every turn is scripted, so the transcript never depends on the
  prompt (which carries random intervention ids, e.g. in the memory
  summary references, that a seeded fake would turn into different
  text on every run): A always asks B the same question (a repeated
  challenge), C opens asking A, D opens with a reply request, and every
  other turn is a distinct argument. Fact-checking, coordination and
  summaries use the regular fake responders."""

  def __init__(self) -> None:
    self.base = SpanishDebateResponder()
    self.turns: dict[str, int] = {}
    self.arguments = iter(ARGUMENTS)

  def __call__(self, request: LLMRequest) -> str:
    if request.metadata.get('purpose') != 'intervention':
      return self.base(request)
    agent = request.metadata['agent_id']
    self.turns[agent] = self.turns.get(agent, 0) + 1
    first = self.turns[agent] == 1
    if agent == A:
      return ASK
    if agent == C and first:
      return OPENING_QUESTION
    if agent == D and first:
      return REPLY_REQUEST
    # A cited, checkable claim, so the fact-checker has work to do.
    return f'Según [F1], {next(self.arguments)}'


def upload_programs(client: TestClient) -> None:
  for index, party_id in enumerate((A, B, C, D)):
    text = (
      f'Transporte público y metro: propuesta {index} sobre abonos, '
      'autobuses y vivienda. '
    ) * 4
    response = client.post(
      '/api/documents',
      files={'file': (f'programa_{index}.txt', text.encode())},
      data={'party_id': party_id},
    )
    assert response.status_code == 201, response.text


STOPPING = ('paused', 'stopped', 'failed', 'awaiting_verification')


def run_to_end(client: TestClient, debate_id: str) -> list[dict[str, Any]]:
  """Start the debate and read until it stops for any reason (so a
  budget pause fails the test instead of hanging it)."""
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    messages = read_until(
      ws,
      lambda m: (
        m['type'] == 'debate.status' and m['payload']['status'] in STOPPING
      ),
      limit=20000,
    )
  assert messages[-1]['payload']['status'] == 'stopped', messages[-1]
  return messages


def test_a_documentary_debate_exercises_every_phase5_feature(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
  llm = FakeLLM(responder=Scenario())
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: llm)
  settings = base_settings(
    tmp_path,
    memory_summary_batch=2,
    fake_price_usd_per_1k_tokens=Decimal('0.005'),
  )
  with TestClient(create_app(settings)) as client:
    assert client.app.state.settings.llm_backend == 'fake'  # type: ignore[attr-defined]
    upload_programs(client)
    response = client.post(
      '/api/debates',
      json={
        'question': '¿Cómo mejorar el transporte público?',
        'party_ids': [A, B, C, D],
        'config': {
          'max_words_per_intervention': 60,
          'pause_after_each_intervention': False,
          'memory_recent_interventions': 2,
        },
      },
    )
    assert response.status_code == 201, response.text
    debate_id = str(response.json()['id'])
    run_rounds(debate_id, 2)

    messages = run_to_end(client, debate_id)

    data = detail(client, debate_id)
    events = trace(client, debate_id)
    challenges = client.get(f'/api/debates/{debate_id}/challenges').json()
    diagnostics = client.get(f'/api/debates/{debate_id}/diagnostics').json()

  turns = party_turns(data)
  speakers = [t['speaker_id'] for t in turns]

  # Parallel openings: four live openings before the first completes,
  # persisted in the configured order.
  first_done = next(
    i for i, m in enumerate(messages) if m['type'] == 'intervention.completed'
  )
  live = [
    m for m in messages[:first_done] if m['type'] == 'intervention.started'
  ]
  assert len(live) == 4
  assert speakers[:4] == [A, B, C, D]
  batch = [e['payload'] for e in events if e['kind'] == 'openings_batch']
  assert [b['event'] for b in batch] == ['started', 'completed']
  assert batch[1]['persisted'] == [A, B, C, D] and batch[1]['failed'] == []

  # Direct challenges and the reply request, resolved over the debate.
  by_kind = {(c['kind'], c['source_agent_id'], c['status']) for c in challenges}
  assert ('question', A, 'answered') in by_kind
  assert ('reply_request', D, 'answered') in by_kind
  assert ('question', A, 'dropped') in by_kind

  # The trace reconstructs the speaker order: the openings batch, then
  # one selection per later turn, with its reason.
  selected = [e for e in events if e['kind'] == 'speaker_selected']
  later = [e for e in selected if e['payload']['reason'] != 'opening']
  assert batch[1]['persisted'] + [e['agent_id'] for e in later] == speakers
  reasons = [e['payload']['reason'] for e in later]
  # Every turn is scripted, so the whole order is deterministic.
  # Round limits no longer cut the scripted order short: only its start
  # is fixed.
  assert speakers[:6] == [A, B, C, D, B, A]
  assert reasons[:2] == ['pending_reply', 'pending_reply']
  assert {'pending_reply', 'reply_request', 'balance_llm'} <= set(reasons)
  # One retrieval per turn, in turn order (documentary grounding).
  retrieval = [e['agent_id'] for e in events if e['kind'] == 'retrieval']
  assert retrieval == speakers

  # The hybrid coordinator broke a real tie: its decision is recorded,
  # explained and metered under `coordinator`.
  ties = [e for e in later if e['payload']['reason'] == 'balance_llm']
  for tie in ties:
    assert tie['payload']['llm_called'] and tie['payload']['llm_used']
    assert tie['payload']['ambiguity']['signals']
    assert len(tie['payload']['ambiguity']['candidates']) >= 2
  decisions = [
    d for d in diagnostics['decisions'] if d['reason'] == 'balance_llm'
  ]
  assert [d['selected'] for d in decisions] == [t['agent_id'] for t in ties]
  assert all(d['llm_used'] for d in decisions)
  coordination = [
    u for u in diagnostics['usage'] if u['agent_id'] == 'coordinator'
  ]
  assert [u['calls'] for u in coordination] == [len(ties)]

  # Memory summaries were made, versioned and used by later turns.
  memory = [e['payload'] for e in events if e['kind'] == 'memory_updated']
  assert [m['version'] for m in memory] == list(range(1, len(memory) + 1))
  assert memory and all(m['status'] == 'valid' for m in memory)
  turn_prompts = [
    r.messages[-1].content
    for r in llm.requests
    if r.metadata.get('purpose') == 'intervention'
  ]
  assert SUMMARY_TITLE not in turn_prompts[0]
  assert any(SUMMARY_TITLE in p for p in turn_prompts[4:])

  # Repetition: A's repeated question is flagged on the transcript too.
  repetition = [e for e in events if e['kind'] == 'repetition']
  assert repetition
  assert {e['agent_id'] for e in repetition} == {A}
  flagged = {e['intervention_id'] for e in repetition}
  for turn in turns:
    if turn['id'] in flagged:
      assert turn['repetition_flags']
      assert turn['content'] == ASK

  # Fact-check verdicts for both rounds.
  verified = [e['payload'] for e in events if e['kind'] == 'verification']
  assert [v['status'] for v in verified] == ['completed', 'completed']
  verdicts = [f['status'] for f in findings(data)]
  assert verdicts and all(verdicts)
  assert data['debate']['status'] == 'stopped'

  # Diagnostics agree with the ledger: per-agent usage sums to the
  # total, which is the debate's cost total, and every metered call went
  # to the fake.
  usage = diagnostics['usage']
  total = diagnostics['total']
  assert sum(Decimal(u['cost_eur']) for u in usage) == Decimal(
    total['cost_eur']
  )
  assert Decimal(total['cost_eur']) == Decimal(data['costs']['total_eur'])
  assert Decimal(total['cost_eur']) > 0
  assert sum(u['calls'] for u in usage) == total['calls'] == len(llm.requests)
  assert sum(p['calls'] for p in diagnostics['by_purpose']) == total['calls']
  by_agent: dict[str, Decimal] = {}
  for u in usage:
    by_agent[u['agent_id']] = by_agent.get(u['agent_id'], Decimal(0)) + (
      Decimal(u['cost_eur'])
    )
  assert by_agent == {
    agent: Decimal(eur) for agent, eur in data['costs']['by_agent'].items()
  }
  systems = {u['agent_id'] for u in usage if u['system_agent']}
  assert {'coordinator', 'summarizer', 'fact_checker'} <= systems
  assert diagnostics['caches']['retrieval_searches'] == len(retrieval)
  assert 'repetition' in {w['kind'] for w in diagnostics['warnings']}


# 2. A pre-Phase-5 database upgrades and stays readable -----------------------


def downgrade_to_v17(path: Path) -> None:
  """Remove every Phase 5 schema addition, as a database last opened by
  the Phase 4.2 code would look."""
  with sqlite3.connect(path) as conn:
    for table in PHASE5_TABLES:
      conn.execute(f'DROP TABLE {table}')
    conn.execute('ALTER TABLE cost_records DROP COLUMN latency_ms')
    # Migration 30 added the call end reason and the citation marker.
    conn.execute('ALTER TABLE cost_records DROP COLUMN end_reason')
    conn.execute('ALTER TABLE intervention_citations DROP COLUMN marker')
    # Phase 6 (migration 24) added the debate title after Phase 5.
    conn.execute('ALTER TABLE debates DROP COLUMN title')
    # Migration 25 added the citation snapshot columns.
    for column in (
      'source_title',
      'effective_date',
      'publication_date',
      'document_version',
    ):
      conn.execute(f'ALTER TABLE intervention_citations DROP COLUMN {column}')
    # Migration 26 added the application setting overrides.
    conn.execute('DROP TABLE app_settings')
    # Migration 29 added the document origin.
    conn.execute('DROP INDEX documents_origin_ref')
    for column in ('origin', 'origin_url', 'origin_ref'):
      conn.execute(f'ALTER TABLE documents DROP COLUMN {column}')
    # Migration 28 added the external citations and verdict evidence.
    conn.execute('DROP TABLE intervention_external_citations')
    conn.execute('DROP TABLE claim_external_evidence')
    # Migration 27 added the external evidence of web search.
    conn.execute('DROP TABLE external_searches')
    conn.execute('DROP TABLE external_sources')
    conn.execute(f'PRAGMA user_version = {PRE_PHASE5_VERSION}')


def schema(conn: sqlite3.Connection) -> dict[str, Any]:
  objects = conn.execute(
    'SELECT type, name, tbl_name FROM sqlite_master WHERE name NOT LIKE'
    " 'sqlite_%' ORDER BY type, name"
  ).fetchall()
  tables = [name for kind, name, _ in objects if kind == 'table']
  columns = {
    table: conn.execute(f'PRAGMA table_info({table})').fetchall()
    for table in tables
  }
  return {'objects': objects, 'columns': columns}


def fresh_v17_schema(path: Path) -> dict[str, Any]:
  with sqlite3.connect(path) as conn:
    for version, sql in enumerate(MIGRATIONS[:PRE_PHASE5_VERSION], start=1):
      conn.executescript(
        f'BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;'
      )
    return schema(conn)


def _strip(value: Any) -> Any:
  if isinstance(value, dict):
    return {k: v for k, v in value.items() if k not in PHASE5_STATE_KEYS}
  return value


def strip_phase5_state(path: Path) -> int:
  """Drop the Phase 5 coordinator / decision fields from every stored
  checkpoint and pending write; the number of values changed."""
  serde = JsonPlusSerializer()
  changed = 0
  with sqlite3.connect(path) as conn:
    rows = conn.execute(
      'SELECT rowid, type, checkpoint FROM checkpoints'
    ).fetchall()
    for rowid, kind, blob in rows:
      checkpoint = serde.loads_typed((kind, blob))
      values = checkpoint['channel_values']
      for channel in ('coordinator', 'decision'):
        if isinstance(values.get(channel), dict):
          values[channel] = _strip(values[channel])
          changed += 1
      new_kind, new_blob = serde.dumps_typed(checkpoint)
      conn.execute(
        'UPDATE checkpoints SET type = ?, checkpoint = ? WHERE rowid = ?',
        (new_kind, new_blob, rowid),
      )
    rows = conn.execute(
      'SELECT rowid, type, value FROM writes'
      " WHERE channel IN ('coordinator', 'decision')"
    ).fetchall()
    for rowid, kind, blob in rows:
      value = serde.loads_typed((kind, blob))
      if isinstance(value, dict):
        new_kind, new_blob = serde.dumps_typed(_strip(value))
        conn.execute(
          'UPDATE writes SET type = ?, value = ? WHERE rowid = ?',
          (new_kind, new_blob, rowid),
        )
        changed += 1
  return changed


def readable(client: TestClient, debate_id: str) -> dict[str, Any]:
  """The REST history of a debate, without the additive fields whose
  rows the downgrade removed (Phase 5 repetition flags, the citation
  marker of migration 30)."""
  data = detail(client, debate_id)
  for turn in data['interventions']:
    turn.pop('repetition_flags', None)
    for citation in turn['citations']:
      citation.pop('marker', None)
  return data


def test_a_pre_phase5_database_upgrades_and_stays_readable(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
  llm = ReliabilityLLM()
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: llm)
  settings = base_settings(tmp_path)

  # A finished debate with citations, verdicts, corrections, a budget
  # change and a moderator message, and a debate paused between rounds.
  llm.contradict = {1}
  with TestClient(create_app(settings)) as client:
    finished = documentary(client, rounds=2, parallel_openings=False)
    llm.hold_checks.set()
    with client.websocket_connect(f'/ws/debates/{finished}') as ws:
      ws.receive_json()
      exchange(ws, command('set_budget', 'b-1', {'max_cost_eur': 40}))
      ws.send_json(command('start', 'c-start'))
      read_until(
        ws,
        lambda m: (
          m['type'] == 'round.completed' and m['payload']['round_number'] == 1
        ),
      )
      exchange(
        ws, command('moderator_message', 'm-1', {'text': '¿Y los plazos?'})
      )
      llm.hold_checks.clear()
      read_until(ws, lambda m: is_status(m, 'stopped'))
    paused = create_debate(
      client,
      party_ids=PARTIES,
      max_words_per_intervention=40,
      rounds=2,
      parallel_openings=False,
    )
    llm.hold_checks.set()
    with client.websocket_connect(f'/ws/debates/{paused}') as ws:
      ws.receive_json()
      ws.send_json(command('start', 'c-start'))
      read_until(
        ws,
        lambda m: (
          m['type'] == 'round.completed' and m['payload']['round_number'] == 1
        ),
      )
      exchange(ws, command('pause', 'p-1'), until='paused')
    llm.hold_checks.clear()
    before = readable(client, finished)
    paused_before = readable(client, paused)

  assert before['debate']['status'] == 'stopped'
  assert any(t['citations'] for t in party_turns(before))
  assert any(t['corrections'] for t in party_turns(before))
  assert findings(before) and before['budget_changes']
  assert moderator_rows(before)
  assert paused_before['debate']['status'] == 'paused'

  downgrade_to_v17(settings.database_path)
  with sqlite3.connect(settings.database_path) as conn:
    downgraded = schema(conn)
  assert downgraded == fresh_v17_schema(tmp_path / 'v17.db')
  assert strip_phase5_state(settings.checkpoints_path) > 0

  with TestClient(create_app(settings)) as client:
    with sqlite3.connect(database(client)) as conn:
      [(version,)] = conn.execute('PRAGMA user_version').fetchall()
    assert version == len(MIGRATIONS)
    # The history reads back exactly as before, with empty Phase 5 data.
    after = readable(client, finished)
    assert after == before
    for turn in detail(client, finished)['interventions']:
      assert turn['repetition_flags'] == []
      # Rows stored before migration 30 keep no marker.
      assert all(c['marker'] is None for c in turn['citations'])
    assert client.get(f'/api/debates/{finished}/challenges').json() == []
    diagnostics = client.get(f'/api/debates/{finished}/diagnostics')
    assert diagnostics.status_code == 200, diagnostics.text
    report = diagnostics.json()
    assert report['decisions'] == [] and report['warnings'] == []
    assert Decimal(report['total']['cost_eur']) == Decimal(
      before['costs']['total_eur']
    )
    with sqlite3.connect(database(client)) as conn:
      commands = conn.execute(
        'SELECT command_id, status FROM moderator_commands'
        ' WHERE debate_id = ? ORDER BY created_at',
        (finished,),
      ).fetchall()
    assert ('b-1', 'accepted') in commands and ('m-1', 'accepted') in commands

    # The paused debate resumes from its old checkpoint and finishes.
    with client.websocket_connect(f'/ws/debates/{paused}') as ws:
      ws.receive_json()
      exchange(ws, command('resume', 'r-1'), until='stopped')
    resumed = readable(client, paused)

  old_turns = party_turns(paused_before)
  new_turns = party_turns(resumed)
  assert new_turns[: len(old_turns)] == old_turns
  assert {t['round_number'] for t in new_turns[len(old_turns) :]} == {2}
  assert resumed['debate']['status'] == 'stopped'


def test_the_suite_never_builds_the_real_adapter() -> None:
  # The guard above is active here as well: building the real adapter
  # fails instead of reaching a provider.
  with pytest.raises(AssertionError, match='litellm adapter'):
    LiteLLMClient(default_model='x', timeout_seconds=1, temperature=0)
