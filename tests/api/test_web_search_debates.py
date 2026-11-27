"""Web search debates end to end over REST and WebSocket (FakeLLM, the
hashing embedder and the fake search provider; no network): external
citations in the detail, the live events and the exports, apart from
local documents; search costs in analytics; deletion cascades."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import PARTY_IDS, ensure_indexed_document, run_rounds
from tests.api.test_debate_history import sql
from tests.api.test_documentary_debates import run_debate

QUESTION = '¿Cuál es la tasa de paro juvenil?'


@pytest.fixture
def web_client(tmp_path: Path) -> Iterator[TestClient]:
  settings = Settings(
    _env_file=None,
    data_dir=tmp_path / 'data',
    fake_stream_delay_seconds=0.0,
    embedding_backend='hashing',
    retrieval_min_score=0.05,
    search_provider='fake',
  )
  with TestClient(create_app(settings)) as test_client:
    yield test_client


def _web_debate(client: TestClient, **config: Any) -> tuple[str, list[Any]]:
  ensure_indexed_document(client)
  response = client.post(
    '/api/debates',
    json={
      'question': QUESTION,
      'party_ids': PARTY_IDS[:2],
      'config': {
        'max_words_per_intervention': 40,
        'pause_after_each_intervention': False,
        'web_search_enabled': True,
        **config,
      },
    },
  )
  assert response.status_code == 201, response.text
  debate_id = str(response.json()['id'])
  run_rounds(debate_id, 1)
  return debate_id, run_debate(client, debate_id)


def _external(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
  return [c for i in items for c in i['external_citations']]


def test_external_citations_reach_rest_ws_and_exports(
  web_client: TestClient,
) -> None:
  debate_id, messages = _web_debate(web_client, fact_check_enabled=False)

  live = [
    m['payload']['intervention']
    for m in messages
    if m['type'] == 'intervention.completed'
  ]
  detail = web_client.get(f'/api/debates/{debate_id}').json()
  cited = _external(detail['interventions'])
  assert cited and _external(live) == cited
  for c in cited:
    assert c['origin'] == 'external'
    assert c['marker'].startswith('W')
    assert c['url'].startswith('https://')
    assert {'title', 'publisher', 'published_date', 'retrieved_at'} <= set(c)
    assert c['excerpt'] and c['source_kind']
  local = [c for i in detail['interventions'] for c in i['citations']]
  assert all('url' not in c for c in local)

  exported = web_client.get(
    f'/api/debates/{debate_id}/export', params={'format': 'json'}
  ).json()
  assert exported['external_sources']
  assert {s['origin'] for s in exported['external_sources']} == {'external'}
  assert all(s['retrieved_at'] for s in exported['external_sources'])
  assert not {s['document_id'] for s in exported['sources']} & {
    s['source_id'] for s in exported['external_sources']
  }
  assert 'búsquedas web' in exported['disclaimer']
  markdown = web_client.get(
    f'/api/debates/{debate_id}/export', params={'format': 'markdown'}
  ).text
  assert '**Fuentes externas citadas (no son documentos locales):**' in (
    markdown
  )
  assert '## Fuentes externas' in markdown
  assert 'recuperada: ' in markdown


def test_search_costs_reach_analytics(web_client: TestClient) -> None:
  debate_id, _ = _web_debate(web_client)

  analytics = web_client.get(f'/api/debates/{debate_id}/analytics').json()

  search = analytics['search']
  assert search['requests'] >= 1
  roles = {r['role'] for r in analytics['by_role']}
  assert 'search' in roles
  assert float(analytics['total_cost_eur']) == pytest.approx(
    float(analytics['usage']['cost_eur']) + float(search['cost_eur'])
  )
  assert float(search['cost_eur']) > 0


def test_deleting_a_web_debate_cascades_its_external_citations(
  web_client: TestClient,
) -> None:
  debate_id, _ = _web_debate(web_client, fact_check_enabled=False)
  before = sql(
    web_client, 'SELECT COUNT(*) FROM intervention_external_citations'
  )
  assert before[0][0] > 0

  response = web_client.delete(
    f'/api/debates/{debate_id}', params={'confirm': 'true'}
  )

  assert response.status_code == 204
  for table in (
    'intervention_external_citations',
    'claim_external_evidence',
    'external_sources',
  ):
    assert sql(web_client, f'SELECT COUNT(*) FROM {table}')[0][0] == 0


def test_markdown_export_shows_external_text_as_text(
  web_client: TestClient,
) -> None:
  debate_id, _ = _web_debate(web_client, fact_check_enabled=False)
  sql(
    web_client,
    'UPDATE external_sources SET title = ?, publisher = ?, excerpt = ?'
    ' WHERE debate_id = ?',
    (
      '[Pulse aquí](https://evil.example/x) <b>urgente</b>',
      '**Editorial** `x`',
      '# Titular ![img](https://evil.example/i.png) | celda',
      debate_id,
    ),
  )

  markdown = web_client.get(
    f'/api/debates/{debate_id}/export', params={'format': 'markdown'}
  ).text

  # No unescaped link, image, inline HTML, emphasis, code or table cell.
  assert not re.search(r'(?<!\\)[\[\]<>*`|]', _external_lines(markdown))
  # Still readable: the words survive, only the markup is escaped.
  assert r'\[Pulse aquí\](https://evil.example/x) \<b\>urgente\</b\>' in (
    markdown
  )
  assert r'\*\*Editorial\*\* \`x\`' in markdown
  assert r'«\# Titular !\[img\](https://evil.example/i.png)' in markdown
  assert r'\| celda' in markdown


def _external_lines(markdown: str) -> str:
  """The lines that render the external sources' text, without their
  own `[Wn]` markers."""
  return '\n'.join(
    re.sub(r'\[W\d+\]', '', line)
    for line in markdown.splitlines()
    if 'evil.example' in line
  )
