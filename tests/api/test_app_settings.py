"""Application-level settings (`/api/settings`, Phase 6 §9)."""

import json
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import PARTY_IDS, ensure_indexed_document


def _entries(client: TestClient) -> dict[str, dict[str, Any]]:
  response = client.get('/api/settings')
  assert response.status_code == 200, response.text
  body = response.json()
  return {e['key']: e for e in body['application'] + body['debate_defaults']}


def _state(client: TestClient) -> Any:
  return client.app.state  # type: ignore[attr-defined]


def _settings(data_dir: Path, **values: Any) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=data_dir,
    embedding_backend='hashing',
    **values,
  )


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
  return tmp_path / 'data'


@pytest.fixture
def app_client(data_dir: Path) -> Iterator[TestClient]:
  with TestClient(create_app(_settings(data_dir))) as client:
    yield client


def test_lists_application_and_debate_default_groups(
  app_client: TestClient,
) -> None:
  body = app_client.get('/api/settings').json()

  application = {e['key']: e for e in body['application']}
  debate = {e['key']: e for e in body['debate_defaults']}
  assert {'default_model', 'retrieval_top_k', 'log_level'} <= set(application)
  assert set(debate) == {
    'max_words_per_intervention',
    'max_cost_eur',
    'fact_check_enabled',
    'memory_recent_interventions',
    'memory_summary_enabled',
    'parallel_openings',
    'pause_after_each_intervention',
  }
  assert not set(application) & set(debate)
  top_k = application['retrieval_top_k']
  assert top_k['group'] == 'application'
  assert top_k['label'] == 'Pasajes recuperados por turno'
  assert top_k['type'] == 'integer'
  assert (top_k['minimum'], top_k['maximum']) == (1, 50)
  assert top_k['value'] == top_k['default'] == 6
  assert top_k['source'] == 'default'
  assert top_k['requires_restart'] is True
  assert top_k['pending_restart'] is False
  assert top_k['locked_by_env'] is False
  words = debate['max_words_per_intervention']
  assert words['group'] == 'debate_defaults'
  assert words['requires_restart'] is False
  assert (words['minimum'], words['maximum']) == (20, 2000)
  assert application['log_level']['choices'] == [
    'DEBUG',
    'INFO',
    'WARNING',
    'ERROR',
    'CRITICAL',
  ]
  assert application['default_model']['choices'] == ['fake/debate']


@pytest.mark.parametrize(
  ('key', 'value'),
  [
    ('retrieval_top_k', 0),
    ('retrieval_top_k', 51),
    ('retrieval_top_k', 'muchos'),
    ('retrieval_min_score', 1.5),
    ('coordinator_timeout_seconds', 0),
    ('log_level', 'VERBOSE'),
    ('default_model', 'no/existe'),
    ('max_words_per_intervention', 10),
    ('max_cost_eur', '0'),
    ('fact_check_enabled', 'quizá'),
  ],
)
def test_rejects_invalid_values_with_spanish_messages(
  app_client: TestClient, key: str, value: Any
) -> None:
  before = _entries(app_client)

  response = app_client.patch('/api/settings', json={key: value})

  assert response.status_code == 422, response.text
  [error] = response.json()['detail']
  assert error['loc'] == ['body', key]
  assert error['msg'].startswith(('Debe', 'Valor', 'El modelo', 'Con '))
  assert _entries(app_client) == before


def test_accepts_valid_values_at_the_bounds(app_client: TestClient) -> None:
  response = app_client.patch(
    '/api/settings',
    json={
      'retrieval_top_k': 50,
      'retrieval_min_score': -1,
      'max_cost_eur': '2.5',
      'fact_check_enabled': False,
    },
  )

  assert response.status_code == 200, response.text
  entries = _entries(app_client)
  assert entries['retrieval_top_k']['value'] == 50
  assert entries['retrieval_top_k']['source'] == 'override'
  assert entries['retrieval_min_score']['value'] == -1
  assert entries['max_cost_eur']['value'] == '2.5'
  assert entries['fact_check_enabled']['value'] is False


def test_rejects_cross_field_combinations(app_client: TestClient) -> None:
  # `retrieval_max_context_chars` must hold one full chunk (1000).
  response = app_client.patch(
    '/api/settings', json={'retrieval_max_context_chars': 500}
  )

  assert response.status_code == 422
  assert response.json()['detail'][0]['msg'].startswith('El valor')


@pytest.mark.parametrize(
  'key', ['no_existe', 'openai_api_key', 'data_dir', 'llm_backend']
)
def test_rejects_unknown_and_non_whitelisted_keys(
  app_client: TestClient, key: str
) -> None:
  response = app_client.patch('/api/settings', json={key: 'x'})

  assert response.status_code == 422
  assert response.json()['detail'] == [
    {
      'loc': ['body', key],
      'msg': 'Ajuste desconocido.',
      'type': 'unknown_setting',
    }
  ]
  assert app_client.delete(f'/api/settings/{key}').status_code == 404


def test_never_exposes_secrets_or_paths(
  monkeypatch: pytest.MonkeyPatch, data_dir: Path
) -> None:
  monkeypatch.setenv('OPENAI_API_KEY', 'sk-very-secret-value')
  monkeypatch.setenv('GEMINI_API_KEY', 'gm-very-secret-value')
  with TestClient(create_app(_settings(data_dir))) as client:
    text = client.get('/api/settings').text

  assert 'very-secret' not in text
  assert str(data_dir) not in text
  for word in ('key', 'secret', 'token', 'password'):
    assert all(word not in k for k in _keys(text))


def _keys(text: str) -> list[str]:
  body = json.loads(text)
  return [e['key'] for e in body['application'] + body['debate_defaults']]


def test_env_value_wins_and_is_read_only(data_dir: Path) -> None:
  settings = _settings(data_dir, retrieval_top_k=9)
  with TestClient(create_app(settings)) as client:
    entry = _entries(client)['retrieval_top_k']
    patched = client.patch('/api/settings', json={'retrieval_top_k': 3})
    deleted = client.delete('/api/settings/retrieval_top_k')

  assert entry['value'] == 9
  assert entry['source'] == 'env'
  assert entry['locked_by_env'] is True
  assert entry['pending_restart'] is False
  assert patched.status_code == 422
  assert patched.json()['detail'][0]['type'] == 'locked_by_env'
  assert 'entorno' in patched.json()['detail'][0]['msg']
  assert deleted.status_code == 409


def test_env_value_wins_over_a_stored_override(data_dir: Path) -> None:
  with TestClient(create_app(_settings(data_dir))) as client:
    client.patch('/api/settings', json={'retrieval_top_k': 3})

  with TestClient(create_app(_settings(data_dir, retrieval_top_k=9))) as client:
    entry = _entries(client)['retrieval_top_k']
    running = _state(client).settings.retrieval_top_k

  assert (entry['value'], entry['source'], running) == (9, 'env', 9)


def test_restart_required_entry_is_pending_until_restart(
  data_dir: Path,
) -> None:
  with TestClient(create_app(_settings(data_dir))) as client:
    client.patch('/api/settings', json={'retrieval_top_k': 3})
    before = _entries(client)['retrieval_top_k']
    running_before = _state(client).settings.retrieval_top_k

  with TestClient(create_app(_settings(data_dir))) as client:
    after = _entries(client)['retrieval_top_k']
    running_after = _state(client).settings.retrieval_top_k
    runner_value = _state(client).runner._settings.retrieval_top_k

  assert (before['value'], before['pending_restart']) == (3, True)
  assert running_before == 6
  assert (after['value'], after['source'], after['pending_restart']) == (
    3,
    'override',
    False,
  )
  assert running_after == runner_value == 3


def test_override_survives_restart_and_reset_restores_default(
  data_dir: Path,
) -> None:
  with TestClient(create_app(_settings(data_dir))) as client:
    client.patch('/api/settings', json={'memory_recent_interventions': 4})

  with TestClient(create_app(_settings(data_dir))) as client:
    survived = _entries(client)['memory_recent_interventions']
    reset = client.delete('/api/settings/memory_recent_interventions')
    after_reset = _entries(client)['memory_recent_interventions']
    defaults = client.get('/api/debates/defaults').json()

  assert (survived['value'], survived['source']) == (4, 'override')
  assert reset.status_code == 200
  assert (after_reset['value'], after_reset['source']) == (10, 'default')
  assert defaults['memory_recent_interventions'] == 10


def test_resetting_a_restart_entry_is_pending_until_restart(
  data_dir: Path,
) -> None:
  with TestClient(create_app(_settings(data_dir))) as client:
    client.patch('/api/settings', json={'retrieval_top_k': 3})

  with TestClient(create_app(_settings(data_dir))) as client:
    client.delete('/api/settings/retrieval_top_k')
    entry = _entries(client)['retrieval_top_k']

  assert (entry['value'], entry['source'], entry['pending_restart']) == (
    6,
    'default',
    True,
  )


def test_debate_defaults_apply_to_the_next_creation_at_once(
  app_client: TestClient,
) -> None:
  response = app_client.patch(
    '/api/settings',
    json={
      'max_words_per_intervention': 120,
      'max_cost_eur': '0.4',
      'fact_check_enabled': False,
      'memory_summary_enabled': False,
      'pause_after_each_intervention': False,
    },
  )
  assert response.status_code == 200, response.text
  defaults = app_client.get('/api/debates/defaults').json()
  ensure_indexed_document(app_client)
  created = app_client.post(
    '/api/debates',
    json={'question': '¿Vivienda?', 'party_ids': PARTY_IDS[:2]},
  )
  explicit = app_client.post(
    '/api/debates',
    json={
      'question': '¿Vivienda?',
      'party_ids': PARTY_IDS[:2],
      'config': {'max_words_per_intervention': 80, 'fact_check_enabled': True},
    },
  )

  assert defaults['max_words_per_intervention'] == 120
  assert defaults['max_cost_eur'] == '0.4'
  assert defaults['fact_check_enabled'] is False
  assert defaults['pause_after_each_intervention'] is False
  assert created.status_code == 201, created.text
  config = created.json()['config']
  assert config['max_words_per_intervention'] == 120
  assert config['max_cost_eur'] == '0.4'
  assert config['fact_check_enabled'] is False
  assert config['pause_after_each_intervention'] is False
  assert explicit.json()['config']['max_words_per_intervention'] == 80
  assert explicit.json()['config']['fact_check_enabled'] is True


def test_memory_summary_override_is_stored_in_the_debate(
  app_client: TestClient,
) -> None:
  ensure_indexed_document(app_client)
  app_client.patch('/api/settings', json={'memory_summary_enabled': False})
  default_off = app_client.post(
    '/api/debates',
    json={'question': '¿Vivienda?', 'party_ids': PARTY_IDS[:2]},
  ).json()['id']
  explicit_on = app_client.post(
    '/api/debates',
    json={
      'question': '¿Vivienda?',
      'party_ids': PARTY_IDS[:2],
      'config': {'memory_summary_enabled': True},
    },
  ).json()['id']

  configs = _stored_configs(app_client)
  assert configs[default_off]['memory_summary_enabled'] is False
  assert configs[explicit_on]['memory_summary_enabled'] is True


def _stored_configs(client: TestClient) -> dict[str, dict[str, Any]]:
  settings = _state(client).settings
  with sqlite3.connect(settings.database_path) as conn:
    rows = conn.execute('SELECT id, config FROM debates').fetchall()
  return {row[0]: json.loads(row[1]) for row in rows}


def test_defaults_and_creation_unchanged_without_overrides(
  app_client: TestClient,
) -> None:
  ensure_indexed_document(app_client)

  defaults = app_client.get('/api/debates/defaults').json()
  created = app_client.post(
    '/api/debates',
    json={'question': '¿Vivienda?', 'party_ids': PARTY_IDS[:2]},
  )

  assert defaults == {
    'max_words_per_intervention': 300,
    'max_cost_eur': '1',
    'web_search_enabled': False,
    'memory_recent_interventions': 10,
    'memory_summary_enabled': True,
    'fact_check_enabled': True,
    'model': 'fake/debate',
    'parallel_openings': True,
    'pause_after_each_intervention': True,
    'max_budget_cap_eur': '100',
    'web_search_available': False,
  }
  assert created.status_code == 201
  assert created.json()['config'] == {
    'max_words_per_intervention': 300,
    'max_cost_eur': '1',
    'web_search_enabled': False,
    'memory_recent_interventions': 10,
    'memory_summary_enabled': True,
    'fact_check_enabled': True,
    'model': 'fake/debate',
    'parallel_openings': True,
    'pause_after_each_intervention': True,
  }


def test_never_writes_the_env_file(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  env_file = tmp_path / '.env'
  env_file.write_bytes(b'AGORA_RETRIEVAL_TOP_K=7\nOPENAI_API_KEY=sk-x\n')
  stamp = os.stat(env_file).st_mtime_ns
  monkeypatch.chdir(tmp_path)
  settings = Settings(data_dir=tmp_path / 'data', embedding_backend='hashing')

  with TestClient(create_app(settings)) as client:
    locked = _entries(client)['retrieval_top_k']
    client.patch('/api/settings', json={'retrieval_min_score': 0.5})
    client.patch('/api/settings', json={'max_cost_eur': '0.3'})
    client.delete('/api/settings/retrieval_min_score')

  assert (locked['value'], locked['source']) == (7, 'env')
  assert (
    env_file.read_bytes() == b'AGORA_RETRIEVAL_TOP_K=7\nOPENAI_API_KEY=sk-x\n'
  )
  assert os.stat(env_file).st_mtime_ns == stamp
