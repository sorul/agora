"""Migration 30 columns: citation markers and call end reasons."""

from datetime import UTC, datetime
from decimal import Decimal

import aiosqlite

from agora.billing.models import CostRecord, TokenUsage
from agora.debate.models import Intervention, InterventionKind
from agora.knowledge.models import Citation
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.recovery_repository import (
  SqliteRecoveryRepository,
)
from tests.persistence.test_trace_repository import add_debate


def citation(chunk: str, marker: str | None) -> Citation:
  return Citation(
    document_id='doc-1',
    chunk_id=chunk,
    filename='pp.pdf',
    page=35,
    excerpt='Más centros de salud.',
    marker=marker,
  )


def record(call_id: str, **fields: object) -> CostRecord:
  return CostRecord.model_validate(
    {
      'call_id': call_id,
      'debate_id': 'd1',
      'agent_id': 'pp',
      'round_number': 1,
      'model': 'fake/debate',
      'usage': TokenUsage(prompt_tokens=4, completion_tokens=1),
      'cost_eur': Decimal('0.001'),
      'purpose': 'intervention',
      'pricing_source': 'settings',
      **fields,
    }
  )


async def test_citation_markers_round_trip(conn: aiosqlite.Connection) -> None:
  await add_debate(conn, 'd1')
  debates = SqliteDebateRepository(conn)
  await debates.append_intervention(
    Intervention(
      id='i1',
      debate_id='d1',
      round_number=1,
      sequence=1,
      speaker_id='pp',
      kind=InterventionKind.REPLY,
      content='Uno [F2]. Dos.',
      citations=(citation('c2', 'F2'), citation('c9', None)),
    )
  )

  [stored] = await debates.list_interventions('d1')

  assert [c.marker for c in stored.citations] == ['F2', None]
  assert stored.content == 'Uno [F2]. Dos.'


async def test_end_reasons_round_trip(conn: aiosqlite.Connection) -> None:
  await add_debate(conn, 'd1')
  costs = SqliteCostRepository(conn)
  await costs.save(record('a' * 32, end_reason='completed'))
  await costs.save(
    record(
      'b' * 32,
      accounting_status='incomplete',
      end_reason='cancelled_web_search_retry',
    )
  )
  await costs.save(record('c' * 32))

  rows = await costs.list_for_debate('d1')

  assert [r.end_reason for r in rows] == [
    'completed',
    'cancelled_web_search_retry',
    None,
  ]
  assert [r.outcome for r in rows] == ['completed', 'cancelled', 'completed']


async def test_a_crash_ends_open_calls_as_interrupted(
  conn: aiosqlite.Connection,
) -> None:
  await add_debate(conn, 'd1')
  costs = SqliteCostRepository(conn)
  await costs.save(record('a' * 32, accounting_status='pending'))
  await costs.save(record('b' * 32, end_reason='completed'))

  assert await SqliteRecoveryRepository(conn).mark_interrupted(
    'd1', reason='server_crash', ended_at=datetime(2026, 11, 28, tzinfo=UTC)
  )

  rows = {r.call_id: r for r in await costs.list_for_debate('d1')}
  assert rows['a' * 32].accounting_status == 'incomplete'
  assert rows['a' * 32].end_reason == 'interrupted'
  # Tokens are kept as recorded; settled rows never change.
  assert rows['a' * 32].usage.completion_tokens == 1
  assert rows['b' * 32].end_reason == 'completed'
