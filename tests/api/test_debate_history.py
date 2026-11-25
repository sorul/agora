"""Debate history: title, listing, rename, delete and duplicate."""

import re
import time
from datetime import datetime
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from agora.api.routes.debates import (
  DELETE_NEEDS_CONFIRMATION,
  DELETE_NEEDS_STOP,
  NO_INDEXED_DOCUMENTS,
)
from tests.api.helpers import (
  PARTY_IDS,
  create_debate,
  is_final_status,
  read_until,
)


def sql(
  client: TestClient, statement: str, params: tuple[Any, ...] = ()
) -> Any:
  """Run one statement on the app's database (test setup only)."""
  database = cast(Any, client.app).state.database
  portal = client.portal
  assert portal is not None

  async def run() -> list[Any]:
    async with database.execute(statement, params) as cursor:
      rows = list(await cursor.fetchall())
    await database.commit()
    return rows

  return portal.call(run)


def checkpoint(client: TestClient, debate_id: str) -> Any:
  """The debate's latest LangGraph checkpoint, or `None`."""
  checkpointer = cast(Any, client.app).state.runner._checkpointer
  portal = client.portal
  assert portal is not None
  config = {'configurable': {'thread_id': debate_id}}
  return portal.call(checkpointer.aget_tuple, config)


def history(client: TestClient, **params: Any) -> dict[str, Any]:
  response = client.get('/api/debates', params=params)
  assert response.status_code == 200, response.text
  return cast(dict[str, Any], response.json())


def ids(page: dict[str, Any]) -> list[str]:
  return [item['id'] for item in page['items']]


def make(client: TestClient, created_at: str, **config: Any) -> str:
  debate_id = create_debate(client, **config)
  sql(
    client,
    'UPDATE debates SET created_at = ? WHERE id = ?',
    (created_at, debate_id),
  )
  return debate_id


def add_cost(client: TestClient, debate_id: str, eur: str) -> None:
  sql(
    client,
    'INSERT INTO cost_records (debate_id, agent_id, round_number, purpose,'
    ' model, prompt_tokens, completion_tokens, cost_eur, estimated,'
    ' pricing_source, created_at, call_id) VALUES (?, ?, 1, ?, ?, 1, 1, ?,'
    " 0, 'x', '2026-01-01T00:00:00+00:00', ?)",
    (debate_id, PARTY_IDS[0], 'intervention', 'm', eur, f'{debate_id}{eur}'),
  )


def add_round(
  client: TestClient, debate_id: str, start: str, end: str | None
) -> None:
  status = 'running' if end is None else 'completed'
  sql(
    client,
    'INSERT INTO rounds VALUES (?, (SELECT COUNT(*) + 1 FROM rounds'
    ' WHERE debate_id = ?), ?, ?, ?)',
    (debate_id, debate_id, status, start, end),
  )


def test_debates_carry_a_default_title_from_their_creation_date(
  client: TestClient,
) -> None:
  debate_id = create_debate(client)

  body = client.get(f'/api/debates/{debate_id}').json()
  debate = body['debate']

  created = datetime.fromisoformat(debate['created_at'])
  assert debate['title'] == f'Debate {created.astimezone():%d/%m/%Y %H:%M}'
  assert re.fullmatch(r'Debate \d\d/\d\d/\d{4} \d\d:\d\d', debate['title'])
  # Everything else of the detail keeps its shape.
  assert debate['status'] == 'created'
  assert debate['question'] == '¿Cómo mejorar el transporte público?'
  assert set(body) >= {'debate', 'participants', 'rounds', 'interventions'}


def test_history_lists_entries_newest_first_with_their_summary(
  client: TestClient,
) -> None:
  old = make(client, '2026-01-01T10:00:00+00:00')
  new = make(client, '2026-02-01T10:00:00+00:00')
  add_cost(client, old, '0.25')
  add_cost(client, old, '0.125')
  add_round(
    client, old, '2026-01-01T10:00:00+00:00', '2026-01-01T10:01:30+00:00'
  )
  add_round(client, old, '2026-01-01T10:02:00+00:00', None)
  sql(
    client,
    'INSERT INTO interventions (id, debate_id, round_number, sequence,'
    ' speaker_id, kind, content, addressed_to, citations, created_at)'
    " VALUES ('i1', ?, 2, 1, ?, 'opening', 'x', '[]', '[]',"
    " '2026-01-01T10:03:00+00:00'),"
    " ('m1', ?, 2, 2, 'moderator', 'moderator', 'y', '[]', '[]',"
    " '2026-01-01T10:04:00+00:00')",
    (old, PARTY_IDS[0], old),
  )

  page = history(client)

  assert page['total'] == 2
  assert page['limit'] == 20
  assert page['offset'] == 0
  assert ids(page) == [new, old]
  entry = page['items'][1]
  detail = client.get(f'/api/debates/{old}').json()['debate']
  assert entry['title'] == detail['title']
  assert entry['question'] == '¿Cómo mejorar el transporte público?'
  assert entry['party_ids'] == PARTY_IDS[:3]
  assert [p['id'] for p in entry['parties']] == PARTY_IDS[:3]
  assert all(p['name'] for p in entry['parties'])
  assert entry['created_at'].startswith('2026-01-01T10:00:00')
  assert entry['status'] == 'created'
  assert entry['completed_rounds'] == 1
  # Party turns only: moderator rows are not interventions of a party.
  assert entry['intervention_count'] == 1
  assert entry['total_cost_eur'] == '0.375'
  # A round is still open: no duration yet.
  assert entry['duration_seconds'] is None
  assert entry['model'] == 'fake/debate'
  assert 'grounding_mode' not in entry
  assert page['items'][0]['total_cost_eur'] == '0'
  assert page['items'][0]['duration_seconds'] is None


def test_history_pagination_is_bounded(client: TestClient) -> None:
  made = [make(client, f'2026-01-0{day}T10:00:00+00:00') for day in (1, 2, 3)]

  page = history(client, limit=2, offset=1)

  assert page['total'] == 3
  assert ids(page) == [made[1], made[0]]
  assert client.get('/api/debates', params={'limit': 101}).status_code == 422
  assert client.get('/api/debates', params={'limit': 0}).status_code == 422
  assert client.get('/api/debates', params={'offset': -1}).status_code == 422


def test_history_searches_title_and_topic_ignoring_case(
  client: TestClient,
) -> None:
  topic = make(client, '2026-01-01T10:00:00+00:00')
  titled = make(client, '2026-01-02T10:00:00+00:00')
  sql(
    client,
    'UPDATE debates SET title = ?, topic = ? WHERE id = ?',
    ('Árbol de la VIVIENDA', '¿Impuestos?', titled),
  )

  assert ids(history(client, q='TRANSPORTE')) == [topic]
  assert ids(history(client, q='árbol')) == [titled]
  assert ids(history(client, q='vivienda')) == [titled]
  assert ids(history(client, q='%')) == []


def test_history_filters_by_parties(client: TestClient) -> None:
  first = create_debate(client, party_ids=PARTY_IDS[:2])
  second = create_debate(client, party_ids=PARTY_IDS[1:3])

  assert ids(history(client, party_id=PARTY_IDS[0])) == [first]
  assert set(ids(history(client, party_id=PARTY_IDS[1]))) == {first, second}
  both = history(client, party_id=[PARTY_IDS[1], PARTY_IDS[2]])
  assert ids(both) == [second]


def test_history_filters_by_status(client: TestClient) -> None:
  created = create_debate(client)
  stopped = create_debate(client)
  sql(client, "UPDATE debates SET status = 'stopped' WHERE id = ?", (stopped,))

  assert ids(history(client, status='stopped')) == [stopped]
  assert set(ids(history(client, status=['stopped', 'created']))) == {
    created,
    stopped,
  }
  assert client.get('/api/debates', params={'status': 'x'}).status_code == 422


def test_history_filters_by_creation_date(client: TestClient) -> None:
  jan = make(client, '2026-01-15T23:59:59+00:00')
  feb = make(client, '2026-02-01T00:00:00+00:00')

  assert ids(history(client, created_from='2026-02-01')) == [feb]
  assert ids(history(client, created_to='2026-01-15')) == [jan]
  assert ids(
    history(client, created_from='2026-01-01', created_to='2026-03-01')
  ) == [feb, jan]


@pytest.mark.parametrize('order', ['asc', 'desc'])
def test_history_sorts_by_cost(client: TestClient, order: str) -> None:
  cheap = make(client, '2026-01-01T10:00:00+00:00')
  dear = make(client, '2026-01-02T10:00:00+00:00')
  free = make(client, '2026-01-03T10:00:00+00:00')
  add_cost(client, cheap, '0.2')
  add_cost(client, dear, '0.9')

  page = history(client, sort='cost', order=order)

  expected = [free, cheap, dear]
  assert ids(page) == (expected if order == 'asc' else expected[::-1])


@pytest.mark.parametrize('order', ['asc', 'desc'])
def test_history_sorts_by_duration(client: TestClient, order: str) -> None:
  short = make(client, '2026-01-01T10:00:00+00:00')
  long = make(client, '2026-01-02T10:00:00+00:00')
  never = make(client, '2026-01-03T10:00:00+00:00')
  open_ = make(client, '2026-01-04T10:00:00+00:00')
  add_round(client, open_, '2026-01-04T10:00:00+00:00', None)
  add_round(
    client, short, '2026-01-01T10:00:00+00:00', '2026-01-01T10:00:10+00:00'
  )
  add_round(
    client, long, '2026-01-02T10:00:00+00:00', '2026-01-02T11:00:00+00:00'
  )

  page = history(client, sort='duration', order=order)

  # No duration (never started, or a round still open): always last,
  # newest first.
  ranked = [short, long] if order == 'asc' else [long, short]
  assert ids(page) == [*ranked, open_, never]
  durations = [item['duration_seconds'] for item in page['items']]
  assert durations[:2] == ([10, 3600] if order == 'asc' else [3600, 10])
  assert durations[2:] == [None, None]


def test_history_rejects_an_unknown_sort(client: TestClient) -> None:
  assert client.get('/api/debates', params={'sort': 'x'}).status_code == 422
  assert client.get('/api/debates', params={'order': 'x'}).status_code == 422


def test_rename_sets_a_trimmed_title_in_any_status(client: TestClient) -> None:
  debate_id = create_debate(client)
  sql(
    client, "UPDATE debates SET status = 'stopped' WHERE id = ?", (debate_id,)
  )

  response = client.patch(
    f'/api/debates/{debate_id}', json={'title': '  Vivienda 2026  '}
  )

  assert response.status_code == 200
  assert response.json()['title'] == 'Vivienda 2026'
  assert response.json()['status'] == 'stopped'
  detail = client.get(f'/api/debates/{debate_id}').json()['debate']
  assert detail['title'] == 'Vivienda 2026'
  assert ids(history(client, q='vivienda 2026')) == [debate_id]


@pytest.mark.parametrize(
  'body', [{'title': '   '}, {'title': 'x' * 201}, {}, {'title': 'a', 'x': 1}]
)
def test_rename_validates_the_title(
  client: TestClient, body: dict[str, Any]
) -> None:
  debate_id = create_debate(client)
  before = client.get(f'/api/debates/{debate_id}').json()['debate']['title']

  response = client.patch(f'/api/debates/{debate_id}', json=body)

  assert response.status_code == 422
  after = client.get(f'/api/debates/{debate_id}').json()['debate']['title']
  assert after == before


def test_rename_an_unknown_debate_is_404(client: TestClient) -> None:
  response = client.patch('/api/debates/nope', json={'title': 'Nuevo'})

  assert response.status_code == 404


def test_delete_needs_explicit_confirmation(client: TestClient) -> None:
  debate_id = create_debate(client)

  for params in ({}, {'confirm': 'false'}):
    response = client.delete(f'/api/debates/{debate_id}', params=params)

    assert response.status_code == 400
    assert response.json()['detail'] == DELETE_NEEDS_CONFIRMATION
  assert client.get(f'/api/debates/{debate_id}').status_code == 200


@pytest.mark.parametrize(
  'status',
  ['running', 'pausing', 'paused', 'awaiting_verification', 'interrupted'],
)
def test_delete_refuses_debates_that_are_not_stopped(
  client: TestClient, status: str
) -> None:
  debate_id = create_debate(client)
  sql(client, 'UPDATE debates SET status = ? WHERE id = ?', (status, debate_id))

  response = client.delete(
    f'/api/debates/{debate_id}', params={'confirm': 'true'}
  )

  assert response.status_code == 409
  assert response.json()['detail'] == DELETE_NEEDS_STOP
  assert (
    client.get(f'/api/debates/{debate_id}').json()['debate']['status'] == status
  )


def test_delete_an_unknown_debate_is_404(client: TestClient) -> None:
  response = client.delete('/api/debates/nope', params={'confirm': 'true'})

  assert response.status_code == 404


def test_delete_keeps_other_debates_documents_and_parties(
  client: TestClient,
) -> None:
  gone = create_debate(client)
  with client.websocket_connect(f'/ws/debates/{gone}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, is_final_status)
  kept = create_debate(client)
  documents = client.get('/api/documents').json()
  parties = client.get('/api/parties').json()
  kept_detail = client.get(f'/api/debates/{kept}').json()

  assert checkpoint(client, gone) is not None

  response = client.delete(f'/api/debates/{gone}', params={'confirm': 'true'})

  assert response.status_code == 204
  assert client.get(f'/api/debates/{gone}').status_code == 404
  assert ids(history(client)) == [kept]
  assert sql(
    client, 'SELECT COUNT(*) FROM interventions WHERE debate_id = ?', (gone,)
  ) == [(0,)]
  assert client.get(f'/api/debates/{kept}').json() == kept_detail
  # Its LangGraph checkpoint (thread id = debate id) is gone too.
  assert checkpoint(client, gone) is None
  assert client.get('/api/documents').json() == documents
  assert client.get('/api/parties').json() == parties


def test_duplicate_copies_the_configuration_only(client: TestClient) -> None:
  source = create_debate(
    client,
    party_ids=PARTY_IDS[:2],
    max_cost_eur='0.5',
    fact_check_enabled=False,
  )
  with client.websocket_connect(f'/ws/debates/{source}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, is_final_status)
  original = client.get(f'/api/debates/{source}').json()['debate']

  response = client.post(f'/api/debates/{source}/duplicate')

  assert response.status_code == 201
  copy = response.json()
  assert copy['id'] != source
  assert copy['status'] == 'created'
  assert copy['question'] == original['question']
  assert copy['party_ids'] == original['party_ids']
  assert copy['config'] == original['config']
  created = datetime.fromisoformat(copy['created_at'])
  assert copy['title'] == f'Debate {created.astimezone():%d/%m/%Y %H:%M}'
  detail = client.get(f'/api/debates/{copy["id"]}').json()
  assert detail['interventions'] == []
  assert detail['rounds'] == []
  assert detail['verifications'] == []
  assert detail['costs']['total_eur'] == '0'


def test_duplicate_needs_an_indexed_document(client: TestClient) -> None:
  source = create_debate(client)
  for document in client.get('/api/documents').json():
    client.delete(f'/api/documents/{document["id"]}')

  response = client.post(f'/api/debates/{source}/duplicate')

  assert response.status_code == 422
  assert response.json()['detail'][0]['msg'] == NO_INDEXED_DOCUMENTS
  assert history(client)['total'] == 1


def test_duplicate_an_unknown_debate_is_404(client: TestClient) -> None:
  assert client.post('/api/debates/nope/duplicate').status_code == 404


def test_opening_a_paused_debate_never_resumes_it(client: TestClient) -> None:
  debate_id = create_debate(client, pause_after_each_intervention=True)
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json({'type': 'start'})
    read_until(ws, is_final_status)
  runner = cast(Any, client.app).state.runner
  before = client.get(f'/api/debates/{debate_id}').json()
  assert before['debate']['status'] == 'paused'

  for _ in range(3):
    client.get(f'/api/debates/{debate_id}')
    history(client)
  time.sleep(0.05)

  after = client.get(f'/api/debates/{debate_id}').json()
  assert after['debate']['status'] == 'paused'
  assert after['interventions'] == before['interventions']
  assert not runner.is_running(debate_id)
