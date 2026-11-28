from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import create_debate, is_final_status, read_until


def make_settings(tmp_path: Path, delay: float = 0.0) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=delay,
    # Debates need an indexed document; never load a real model.
    embedding_backend='hashing',
  )


def test_snapshot_cursor_survives_a_restart(tmp_path: Path) -> None:
  settings = make_settings(tmp_path)
  with TestClient(create_app(settings)) as client:
    debate_id = create_debate(client)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start'})
      messages = read_until(ws, is_final_status)

  with TestClient(create_app(settings)) as client:
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      snapshot = ws.receive_json()
    detail = client.get(f'/api/debates/{debate_id}').json()

  before = max(m['seq'] for m in messages)
  assert snapshot['seq'] >= before
  completed = {
    m['intervention_id']: m['seq']
    for m in messages
    if m['type'] == 'intervention.completed'
  }
  for interventions in (
    snapshot['payload']['interventions'],
    detail['interventions'],
  ):
    assert {i['id']: i['event_seq'] for i in interventions} == completed


def test_reconnecting_mid_debate_yields_no_duplicates(tmp_path: Path) -> None:
  settings = make_settings(tmp_path, delay=0.002)
  with TestClient(create_app(settings)) as client:
    debate_id = create_debate(client, max_words_per_intervention=30)
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      ws.receive_json()
      ws.send_json({'type': 'start'})
      first = read_until(ws, lambda m: m['type'] == 'intervention.completed')
      read_until(ws, lambda m: m['type'] == 'intervention.token')
    with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
      snapshot = ws.receive_json()
      second = read_until(ws, is_final_status)
    final = client.get(f'/api/debates/{debate_id}').json()

  cursor = snapshot['seq']
  assert cursor >= max(m['seq'] for m in first)
  seqs = [m['seq'] for m in second]
  assert seqs == sorted(set(seqs))
  assert seqs[0] > cursor
  known = {i['id'] for i in snapshot['payload']['interventions']}
  later = {
    m['intervention_id']
    for m in second
    if m['type'] == 'intervention.completed'
  }
  assert not known & later
  assert known | later == {i['id'] for i in final['interventions']}
  live: dict[str, Any] | None = snapshot['payload']['live_intervention']
  if live is not None:
    tokens = [
      m['payload']['text']
      for m in second
      if m['type'] == 'intervention.token'
      and m['intervention_id'] == live['intervention_id']
    ]
    [content] = [
      i['content']
      for i in final['interventions']
      if i['id'] == live['intervention_id']
    ]
    assert live['text'] + ''.join(tokens) == content
