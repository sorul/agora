"""Round verifications over REST and WebSocket (FakeLLM and the hashing
embedder; no network)."""

from fastapi.testclient import TestClient

from agora.api.app import create_app
from agora.config import Settings
from tests.api.helpers import PARTY_IDS, create_debate
from tests.api.test_documentary_debates import run_debate, upload_programs

FINDING_FIELDS = {
  'claim_id',
  'ref',
  'round_number',
  'resolution',
  'resolved_by_intervention_id',
  'resolved_at',
  'intervention_id',
  'speaker_id',
  'party_id',
  'target_party_id',
  'kind',
  'quote',
  'text',
  'status',
  'explanation',
  'uncertainty',
  'flags',
  'from_cache',
  'verified_at',
  'evidence',
}
EVIDENCE_FIELDS = {
  'marker',
  'document_id',
  'chunk_id',
  'filename',
  'party_id',
  'excerpt',
  'relation',
  'publication_date',
  'document_version',
}


def create_documentary(client: TestClient, **config: object) -> str:
  return create_debate(
    client,
    party_ids=PARTY_IDS[:2],
    grounding_mode='documentary',
    max_words_per_intervention=60,
    **config,
  )


def test_documentary_rounds_are_verified_live_and_in_the_detail(
  client: TestClient,
) -> None:
  upload_programs(client)
  debate_id = create_documentary(client, rounds=2)

  messages = run_debate(client, debate_id)

  live = [m for m in messages if m['type'] == 'round.verified']
  assert [m['payload']['round_number'] for m in live] == [1, 2]
  assert all(m['intervention_id'] is None for m in live)
  detail = client.get(f'/api/debates/{debate_id}').json()
  verifications = detail['verifications']
  assert verifications == [m['payload'] for m in live]
  assert [v['status'] for v in verifications] == ['completed', 'completed']
  interventions = {i['id'] for i in detail['interventions']}
  findings = [f for v in verifications for f in v['findings']]
  assert findings
  for verification in verifications:
    assert verification['claim_count'] == len(verification['findings'])
    assert verification['model'] == 'fake/debate'
    assert verification['error'] is None
    assert verification['cost_eur'] == '0'
    assert verification['completed_at'] is not None
  for finding in findings:
    assert set(finding) == FINDING_FIELDS
    assert finding['intervention_id'] in interventions
    assert finding['status'] in ('supported', 'insufficient_evidence')
    assert finding['ref'].startswith('V-') and len(finding['ref']) >= 8
    assert finding['resolution'] == 'open'
    for passage in finding['evidence']:
      assert set(passage) == EVIDENCE_FIELDS
  # Verification calls are part of the debate's costs.
  assert 'fact_checker' in detail['costs']['by_agent']


def test_snapshot_carries_the_verifications(client: TestClient) -> None:
  upload_programs(client)
  debate_id = create_documentary(client)
  run_debate(client, debate_id)

  with client.websocket_connect(f'/ws/debates/{debate_id}') as ws:
    snapshot = ws.receive_json()

  detail = client.get(f'/api/debates/{debate_id}').json()
  assert snapshot['type'] == 'debate.snapshot'
  assert snapshot['payload']['verifications'] == detail['verifications']
  assert len(detail['verifications']) == 1


def test_simulation_rounds_are_not_applicable(client: TestClient) -> None:
  debate_id = create_debate(client, party_ids=PARTY_IDS[:2], rounds=2)

  run_debate(client, debate_id)

  detail = client.get(f'/api/debates/{debate_id}').json()
  assert [(v['status'], v['findings']) for v in detail['verifications']] == [
    ('not_applicable', []),
    ('not_applicable', []),
  ]
  assert 'fact_checker' not in detail['costs']['by_agent']


def test_fact_checking_can_be_disabled_per_debate(client: TestClient) -> None:
  upload_programs(client)
  debate_id = create_documentary(client, fact_check_enabled=False)

  run_debate(client, debate_id)

  detail = client.get(f'/api/debates/{debate_id}').json()
  assert detail['debate']['config']['fact_check_enabled'] is False
  assert [v['status'] for v in detail['verifications']] == ['not_applicable']


def test_a_debate_without_verifications_lists_none(client: TestClient) -> None:
  debate_id = create_debate(client)

  detail = client.get(f'/api/debates/{debate_id}').json()

  assert detail['verifications'] == []
  assert detail['debate']['config']['fact_check_enabled'] is True


def test_verifications_survive_a_restart(settings: Settings) -> None:
  with TestClient(create_app(settings)) as first:
    upload_programs(first)
    debate_id = create_documentary(first)
    run_debate(first, debate_id)
    before = first.get(f'/api/debates/{debate_id}').json()['verifications']

  with TestClient(create_app(settings)) as second:
    after = second.get(f'/api/debates/{debate_id}').json()['verifications']

  assert after == before
  assert [v['status'] for v in after] == ['completed']
