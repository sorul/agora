"""Phase 6 end to end (brief §14, scenarios 6 and 7): debates with
external search disabled and with the deterministic fake search provider
(`search_provider='fake'`), through the real app, REST and the debate
WebSocket with the scripted `FakeLLM` (no network, no paid calls).

- Disabled: no search object is built and no provider is ever called,
  whether the capability is off globally or the debate did not opt in.
- Enabled: a speaker's `[Wn]` citation and the fact-checker's external
  evidence are persisted, search costs reach analytics and the debate's
  budget ledger, exports mark external sources, and one source reaches
  the local corpus only when promoted explicitly.
"""

import json
import re
import sqlite3
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pytest
from fastapi.testclient import TestClient

from agora.api import app as app_module
from agora.api.app import create_app
from agora.config import Settings
from agora.llm.fake import FakeLLM
from agora.llm.fake_fact_check import VERIFICATION_PURPOSE
from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.litellm_client import LiteLLMClient
from agora.llm.ports import LLMRequest
from agora.search.disabled import DisabledSearchProvider
from agora.search.fake import FakeSearchProvider
from agora.search.service import ExternalSearchService
from tests.api.helpers import PARTY_IDS, ensure_indexed_document, run_rounds
from tests.integration.test_phase4_moderation import (
  command,
  detail,
  findings,
  is_status,
  party_turns,
  read_until,
)

QUESTION = '¿Cuál es la tasa de paro juvenil?'
PARTIES = PARTY_IDS[:2]
SEARCH_TABLES = (
  'external_searches',
  'external_sources',
  'intervention_external_citations',
  'claim_external_evidence',
)


@pytest.fixture(autouse=True)
def _fake_backend_only(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
  """Any call into the real provider adapter fails the test."""

  def refuse(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError('the litellm adapter must never be used')

  for name in ('__init__', 'complete', 'stream'):
    monkeypatch.setattr(LiteLLMClient, name, refuse)
  yield


# A claim block with external evidence, as the fact-check prompt lists it.
EXTERNAL_BLOCK = re.compile(
  r'<fuentes_externas ref="(?P<ref>A\d+)">(?P<body>.*?)</fuentes_externas>',
  re.DOTALL,
)


class WebFactCheckResponder:
  """The fake Spanish responder, except that a verdict whose claim
  carries external evidence `[W1]` cites it (the regular fake
  fact-checker only ever cites local passages)."""

  def __init__(self) -> None:
    self.base = SpanishDebateResponder()

  def __call__(self, request: LLMRequest) -> str:
    answer = self.base(request)
    if request.metadata.get('purpose') != VERIFICATION_PURPOSE:
      return answer
    prompt = request.messages[-1].content
    external = {
      m['ref'] for m in EXTERNAL_BLOCK.finditer(prompt) if '[W1]' in m['body']
    }
    body = json.loads(answer)
    for verdict in body['verdicts']:
      if verdict['claim_ref'] in external:
        verdict['status'] = 'supported'
        verdict['uncertainty'] = 'medium'
        verdict['evidence'] = [
          *verdict.get('evidence', []),
          {'marker': 'W1', 'relation': 'supports'},
        ]
    return json.dumps(body, ensure_ascii=False)


@pytest.fixture(autouse=True)
def llm(monkeypatch: pytest.MonkeyPatch) -> FakeLLM:
  fake = FakeLLM(responder=WebFactCheckResponder())
  monkeypatch.setattr(app_module, 'build_inner_llm', lambda settings: fake)
  return fake


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> list[str]:
  """The debate id of every `ExternalSearchService` built."""
  built: list[str] = []
  init = ExternalSearchService.__init__

  def spy(self: ExternalSearchService, debate_id: str, **kwargs: Any) -> None:
    built.append(debate_id)
    init(self, debate_id, **kwargs)

  monkeypatch.setattr(ExternalSearchService, '__init__', spy)
  return built


def web_settings(tmp_path: Path, provider: Literal['none', 'fake']) -> Settings:
  return Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.0,
    embedding_backend='hashing',
    retrieval_min_score=0.05,
    fake_price_usd_per_1k_tokens=Decimal('0.005'),
    search_provider=provider,
  )


def create(client: TestClient, **config: Any) -> Any:
  ensure_indexed_document(client)
  return client.post(
    '/api/debates',
    json={
      'question': QUESTION,
      'party_ids': PARTIES,
      'config': {
        'max_words_per_intervention': 40,
        'pause_after_each_intervention': False,
        **config,
      },
    },
  )


def run(client: TestClient, **config: Any) -> str:
  """Create a debate and run it until the moderator stops it."""
  response = create(client, **config)
  assert response.status_code == 201, response.text
  debate_id = str(response.json()['id'])
  run_rounds(debate_id, 1)
  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    ws.receive_json()
    ws.send_json(command('start', 'c-start'))
    read_until(ws, lambda m: is_status(m, 'stopped'), limit=20_000)
  return debate_id


def count(settings: Settings, table: str) -> int:
  with sqlite3.connect(settings.database_path) as conn:
    [(total,)] = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchall()
  return int(total)


def search_ledger(settings: Settings, debate_id: str) -> Decimal:
  with sqlite3.connect(settings.database_path) as conn:
    found = conn.execute(
      "SELECT cost_eur FROM cost_records WHERE purpose = 'search'"
      ' AND debate_id = ?',
      (debate_id,),
    ).fetchall()
  return sum((Decimal(eur) for (eur,) in found), Decimal(0))


def assert_no_web_search(
  client: TestClient, settings: Settings, debate_id: str
) -> None:
  data = detail(client, debate_id)
  assert data['debate']['status'] == 'stopped'
  assert party_turns(data)
  assert all(t['external_citations'] == [] for t in data['interventions'])
  for table in SEARCH_TABLES:
    assert count(settings, table) == 0, table
  assert search_ledger(settings, debate_id) == 0
  analytics = client.get(f'/api/debates/{debate_id}/analytics').json()
  assert analytics['search']['requests'] == 0
  assert analytics['total_cost_eur'] == analytics['usage']['cost_eur']
  assert 'search' not in {r['role'] for r in analytics['by_role']}
  sources = client.get(f'/api/debates/{debate_id}/external-sources')
  assert sources.status_code == 200 and sources.json() == []
  exported = client.get(
    f'/api/debates/{debate_id}/export', params={'format': 'json'}
  ).json()
  assert exported['external_sources'] == []


# 6. Running a debate with external search disabled -------------------------


def test_without_a_search_provider_the_web_is_never_reached(
  tmp_path: Path,
  monkeypatch: pytest.MonkeyPatch,
  services: list[str],
) -> None:
  searches: list[str] = []

  async def spy(self: Any, query: str, **kwargs: Any) -> Any:
    searches.append(query)
    raise AssertionError('the disabled provider must never be called')

  monkeypatch.setattr(DisabledSearchProvider, 'search', spy)
  settings = web_settings(tmp_path, 'none')
  with TestClient(create_app(settings)) as client:
    assert isinstance(
      client.app.state.search_provider,  # type: ignore[attr-defined]
      DisabledSearchProvider,
    )
    defaults = client.get('/api/debates/defaults').json()
    refused = create(client, web_search_enabled=True)
    debate_id = run(client)
    assert_no_web_search(client, settings, debate_id)
    config = detail(client, debate_id)['debate']['config']

  assert defaults['web_search_available'] is False
  assert defaults['web_search_enabled'] is False
  assert refused.status_code == 422, refused.text
  assert config['web_search_enabled'] is False
  assert services == []
  assert searches == []


def test_a_debate_that_did_not_opt_in_never_searches(
  tmp_path: Path, services: list[str]
) -> None:
  settings = web_settings(tmp_path, 'fake')
  with TestClient(create_app(settings)) as client:
    provider = client.app.state.search_provider  # type: ignore[attr-defined]
    assert isinstance(provider, FakeSearchProvider)
    debate_id = run(client, web_search_enabled=False)
    assert_no_web_search(client, settings, debate_id)

  assert services == []
  assert provider.calls == []


# 7. Running a debate with an enabled fake search provider -----------------


def test_a_web_search_debate_with_the_fake_provider(
  tmp_path: Path, services: list[str], llm: FakeLLM
) -> None:
  settings = web_settings(tmp_path, 'fake')
  with TestClient(create_app(settings)) as client:
    provider = client.app.state.search_provider  # type: ignore[attr-defined]
    defaults = client.get('/api/debates/defaults').json()
    debate_id = run(client, web_search_enabled=True, fact_check_enabled=True)
    data = detail(client, debate_id)
    analytics = client.get(f'/api/debates/{debate_id}/analytics').json()
    calls = len(llm.requests)
    searched = len(provider.calls)
    exported = client.get(
      f'/api/debates/{debate_id}/export', params={'format': 'json'}
    ).json()
    markdown = client.get(
      f'/api/debates/{debate_id}/export', params={'format': 'markdown'}
    ).text
    diagnostics = client.get(
      f'/api/debates/{debate_id}/diagnostics/export'
    ).json()
    documents_before = client.get('/api/documents').json()
    listed = client.get(f'/api/debates/{debate_id}/external-sources').json()
    chosen = next(
      s['source_id']
      for s in listed
      if s['source_id']
      in {c['source_id'] for c in exported['external_sources']}
    )
    unconfirmed = client.post(
      f'/api/debates/{debate_id}/external-sources/{chosen}/promote', json={}
    )
    after_refusal = client.get('/api/documents').json()
    promoted = client.post(
      f'/api/debates/{debate_id}/external-sources/{chosen}/promote',
      json={'confirm': True},
    )
    documents_after = client.get('/api/documents').json()
    relisted = client.get(f'/api/debates/{debate_id}/external-sources').json()
    reading_calls = len(llm.requests), len(provider.calls)

  assert defaults['web_search_available'] is True
  assert services == [debate_id]
  assert searched >= 1
  # Reading, exporting and promoting never call the LLM or the provider.
  assert reading_calls == (calls, searched)

  # A speaker's `[Wn]` citation, persisted apart from local citations.
  cited = [c for t in party_turns(data) for c in t['external_citations']]
  assert cited
  for citation in cited:
    assert citation['origin'] == 'external'
    assert citation['marker'].startswith('W')
    assert citation['url'].startswith('https://')
    assert citation['retrieved_at']
  marked = [t for t in party_turns(data) if t['external_citations']]
  assert all(
    f'[{c["marker"]}]' in t['content']
    for t in marked
    for c in t['external_citations']
  )
  assert count(settings, 'intervention_external_citations') == len(cited)

  # The fact-checker's external evidence.
  evidence = [e for f in findings(data) for e in f['external_evidence']]
  assert evidence
  assert count(settings, 'claim_external_evidence') == len(evidence)

  # Search costs in analytics and in the debate's budget ledger.
  search = analytics['search']
  assert search['requests'] == count(settings, 'external_searches') >= 1
  ledger = search_ledger(settings, debate_id)
  assert ledger > 0
  assert Decimal(search['cost_eur']) == ledger
  assert (
    Decimal(analytics['total_cost_eur'])
    == Decimal(analytics['usage']['cost_eur']) + ledger
  )
  assert Decimal(data['costs']['total_eur']) == Decimal(
    analytics['total_cost_eur']
  )
  assert 'search' in {r['role'] for r in analytics['by_role']}
  assert len(diagnostics['search_requests']) == search['requests']

  # Exports mark external sources apart from local documents.
  assert exported['external_sources']
  assert {s['origin'] for s in exported['external_sources']} == {'external'}
  assert 'búsquedas web' in exported['disclaimer']
  assert '## Fuentes externas' in markdown
  assert Decimal(exported['costs']['total_cost_eur']) == Decimal(
    analytics['total_cost_eur']
  )

  # Nothing reaches the local corpus until one source is promoted.
  assert not any(d['origin'] == 'web' for d in documents_before)
  assert unconfirmed.status_code == 400
  assert after_refusal == documents_before
  assert promoted.status_code == 201, promoted.text
  document = promoted.json()['document']
  assert document['origin'] == 'web'
  assert document['status'] == 'indexed'
  web = [d for d in documents_after if d['origin'] == 'web']
  assert [d['id'] for d in web] == [document['id']]
  assert len(documents_after) == len(documents_before) + 1
  flags = {s['source_id']: s['promoted'] for s in relisted}
  assert flags[chosen] is True
  assert sum(flags.values()) == 1
