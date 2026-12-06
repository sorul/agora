"""Diagnostic export of one debate: its operational record as one JSON
document for investigating failures with a development agent (brief
§10).

Built only from persisted records (no LLM call, never resumes, any
status): the debate's status and non-text settings, rounds, every trace
event with its component and correlation identifiers, moderator
commands, the LLM ledger (model, provider, tokens, cost, accounting
status, latency), external search requests (provider, cost, status;
never queries or results), the analytics of `agora.analytics` (cost accounting,
retrieval, verification and coordination metrics; never recomputed),
retrieval logs and errors (debate failure, `execution_failed` events,
failed LLM calls and search requests).

Each call states why it ended (`end_reason`, `agora.billing.models.
CallEndReason`) and its coarse `outcome`. Cancellations (a gap
web-search retry, the word limit, a moderator pause, stop or message)
are expected and listed apart under `call_outcomes`, never under
`errors`; `call_outcomes` also counts the calls per end reason. Rows
stored before migration 30 have no end reason: an interrupted one is
`unknown` and stays under `errors` (schema version 2; version 1 listed
every interrupted call as `failed_or_cancelled_*` under `errors`).

Excluded by default (`EXCLUDED`): credentials (every value goes through
`redact`), complete prompts, document and transcript text, the debate
topic and moderator text, and any hidden model reasoning. Agora never
stores prompts or reasoning; trace payloads are cleaned again here:
only the known non-text keys of each trace kind (`ALLOWED_KEYS`) are
exported, so an unknown key is dropped at any depth.
"""

import dataclasses
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any, get_args

import aiosqlite

from agora.analytics.service import (
  debate_analytics,
  end_reason_counts,
  group_usage,
  split_search,
)
from agora.billing.models import CostRecord
from agora.debate.challenges import ChallengeKind
from agora.debate.errors import DebateNotFoundError
from agora.debate.models import Debate, DebateStatus
from agora.observability.llm import provider_of
from agora.observability.redaction import REDACTED, is_secret_key, redact
from agora.observability.trace import TraceEvent
from agora.persistence.sqlite.analytics_repository import (
  SqliteAnalyticsRepository,
)
from agora.persistence.sqlite.cost_repository import SqliteCostRepository
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.moderator_command_repository import (
  SqliteModeratorCommandRepository,
)
from agora.persistence.sqlite.retrieval_log_repository import (
  SqliteRetrievalLogRepository,
)
from agora.persistence.sqlite.round_repository import SqliteRoundRepository
from agora.persistence.sqlite.trace_repository import SqliteTraceRepository
from agora.verification.models import VerificationStatus

__all__ = [
  'ALLOWED_KEYS',
  'COMPONENTS',
  'EXCLUDED',
  'SCHEMA_VERSION',
  'build_diagnostic_export',
  'clean_payload',
]

SCHEMA_VERSION = 2
KIND = 'agora.debate_diagnostics'

EXCLUDED = (
  'credentials',
  'prompts',
  'document_contents',
  'transcript_text',
  'topic_and_moderator_text',
  'model_reasoning',
)

# The payload keys exported per trace kind (dotted for nested mappings,
# also inside lists): identifiers, codes, counts, scores,
# timings and flags. Any other key, or a kind without an entry, is
# dropped, so a new payload field never reaches the export with text.
ALLOWED_KEYS: dict[str, frozenset[str]] = {
  'speaker_selected': frozenset(
    {
      'reason',
      'rule',
      'sequence',
      'deferred',
      'eligible',
      'ambiguity',
      'ambiguity.candidates',
      'ambiguity.signals',
      'ambiguity.fallback',
      'llm_called',
      'llm_used',
      'llm_call_id',
      'llm_rejected',
      'llm_rejected.cause',
      'llm_rejected.speaker',
      'fallback_reason',
      'note',
      'pending_challenges',
      *(f'pending_challenges.{kind}' for kind in get_args(ChallengeKind)),
    }
  ),
  'moderator_command': frozenset(
    {
      'command_id',
      'type',
      'outcome',
      'code',
      'expected_status',
      'received_at',
      'settled_at',
      'recovered',
      'message_kind',
      'addressed_to',
      'refers_to_intervention_id',
      'max_cost_eur',
    }
  ),
  'challenge': frozenset(
    {
      'event',
      'challenge_id',
      'kind',
      'source',
      'target',
      'status',
      'reason',
      'acronym',
    }
  ),
  'topic_changed': frozenset(
    {'topic_chars', 'sequence', 'dropped_challenges', 'command_id'}
  ),
  'retrieval': frozenset(
    {
      'duration_ms',
      'query_length',
      'passages',
      'candidates',
      'top_score',
      'min_score',
      'document_ids',
      'empty_reason',
      'error',
      'cache_hit',
      'party_filter',
      'party_quota',
    }
  ),
  'verification': frozenset(
    {
      'attempt',
      'status',
      'error',
      'claims_extracted',
      'claims_verifiable',
      'claims_verified',
      'verdicts',
      *(f'verdicts.{status.value}' for status in VerificationStatus),
      'evidence_ids',
      'external_source_ids',
      'extraction_cache_hit',
      'verification_cache_hits',
      'llm_calls',
      'llm_call_ids',
      'cost_eur',
      'latency_ms',
      'web_searches',
      'web_search_failures',
    }
  ),
  'memory_updated': frozenset(
    {
      'status',
      'reason',
      'version',
      'covers_through_sequence',
      'batch_size',
      'chars',
      'trimmed',
      'dropped_items',
      'downgraded_items',
      'llm_call_id',
      'model',
    }
  ),
  'budget_paused': frozenset({'reason'}),
  'execution_failed': frozenset({'stage', 'reason', 'error_type'}),
  'openings_batch': frozenset(
    {
      'event',
      'reason',
      'concurrency',
      'party_ids',
      'persisted',
      'failed',
      'reserved_eur',
    }
  ),
  'repetition': frozenset(
    {
      'kind',
      'reason',
      'challenge_id',
      'compared_intervention_id',
      'counterpart_id',
      'ngram_score',
      'embedding_score',
      'after_topic_change',
    }
  ),
}

# The component that records each trace kind.
COMPONENTS: dict[str, str] = {
  'speaker_selected': 'coordinator',
  'moderator_command': 'moderator_commands',
  'challenge': 'challenges',
  'topic_changed': 'moderation',
  'retrieval': 'retrieval',
  'verification': 'fact_checker',
  'memory_updated': 'memory_keeper',
  'budget_paused': 'budget',
  'execution_failed': 'runner',
  'openings_batch': 'parallel_openings',
  'repetition': 'repetition_detector',
}

# Settings exported as they are: none holds free text.
_CONFIG_FIELDS = (
  'max_words_per_intervention',
  'parallel_openings',
  'pause_after_each_intervention',
  'web_search_enabled',
  'fact_check_enabled',
  'memory_recent_interventions',
  'memory_summary_enabled',
  'max_cost_eur',
  'model',
)


def clean_payload(kind: str, payload: Mapping[str, Any]) -> dict[str, Any]:
  """`payload` of a `kind` event with only its `ALLOWED_KEYS` (at any
  depth), redacted."""
  allowed = ALLOWED_KEYS.get(kind, frozenset())
  cleaned = _allowed(payload, allowed, '')
  assert isinstance(cleaned, dict)
  return cleaned


def _allowed(value: Any, allowed: frozenset[str], path: str) -> Any:
  if isinstance(value, Mapping):
    kept: dict[str, Any] = {}
    for key, item in value.items():
      name = f'{path}{key}'
      if name not in allowed:
        continue
      kept[str(key)] = (
        REDACTED
        if is_secret_key(str(key))
        else _allowed(item, allowed, f'{name}.')
      )
    return kept
  if isinstance(value, list | tuple):
    # Mappings in a list use the list key's paths.
    return [_allowed(v, allowed, path) for v in value]
  return redact(value)


def _jsonable(value: Any) -> Any:
  if dataclasses.is_dataclass(value) and not isinstance(value, type):
    return {
      f.name: _jsonable(getattr(value, f.name))
      for f in dataclasses.fields(value)
    }
  if isinstance(value, Mapping):
    return {str(k): _jsonable(v) for k, v in value.items()}
  if isinstance(value, list | tuple):
    return [_jsonable(v) for v in value]
  if isinstance(value, Decimal):
    return str(value)
  if isinstance(value, datetime):
    return value.isoformat()
  return value


def _event(event: TraceEvent) -> dict[str, Any]:
  return {
    'id': event.id,
    'ts': event.ts.isoformat(),
    'kind': event.kind,
    'component': COMPONENTS.get(event.kind, 'unknown'),
    'debate_id': event.debate_id,
    'round_number': event.round_number,
    'intervention_id': event.intervention_id,
    'agent_id': event.agent_id,
    'payload': clean_payload(event.kind, event.payload),
  }


def _call(record: CostRecord) -> dict[str, Any]:
  return {
    'call_id': record.call_id,
    'created_at': record.created_at.isoformat(),
    'agent_id': record.agent_id,
    'purpose': record.purpose,
    'round_number': record.round_number,
    'intervention_id': record.intervention_id,
    'model': record.model,
    'provider': provider_of(record.model),
    'accounting_status': record.accounting_status,
    'estimated': record.estimated,
    'prompt_tokens': record.usage.prompt_tokens,
    'completion_tokens': record.usage.completion_tokens,
    'cost_eur': str(record.cost_eur),
    'pricing_source': record.pricing_source,
    'latency_ms': record.latency_ms,
    'end_reason': record.end_reason,
    'outcome': record.outcome,
  }


# Outcomes reported under `errors` (`unknown`: an interrupted row stored
# before the end reason existed).
_ERROR_OUTCOMES = frozenset({'failed', 'unknown'})


def _outcomes(
  records: list[CostRecord],
  render: Callable[[CostRecord], dict[str, Any]],
) -> dict[str, Any]:
  return {
    'cancelled': [render(r) for r in records if r.outcome == 'cancelled'],
    'by_end_reason': end_reason_counts(records),
  }


def _search(record: CostRecord) -> dict[str, Any]:
  return {
    'call_id': record.call_id,
    'created_at': record.created_at.isoformat(),
    'agent_id': record.agent_id,
    'round_number': record.round_number,
    'intervention_id': record.intervention_id,
    'provider': record.model,
    'accounting_status': record.accounting_status,
    'cost_eur': str(record.cost_eur),
    'pricing_source': record.pricing_source,
    'latency_ms': record.latency_ms,
    'end_reason': record.end_reason,
    'outcome': record.outcome,
  }


def _debate(debate: Debate) -> dict[str, Any]:
  config = debate.config.model_dump(mode='json')
  return {
    'id': debate.id,
    'title': debate.title,
    'status': debate.status.value,
    'status_reason': debate.status_reason,
    'created_at': debate.created_at.isoformat(),
    'party_ids': list(debate.party_ids),
    'topic_chars': len(debate.topic),
    'config': {k: config.get(k) for k in _CONFIG_FIELDS},
  }


async def build_diagnostic_export(
  conn: aiosqlite.Connection,
  debate_id: str,
  *,
  default_model: str,
  generated_at: datetime,
) -> dict[str, Any]:
  """The diagnostic document of `debate_id` (JSON-ready);
  `DebateNotFoundError` when it does not exist. Read-only."""
  debate = await SqliteDebateRepository(conn).get(debate_id)
  if debate is None:
    raise DebateNotFoundError(debate_id)
  analytics = await debate_analytics(SqliteAnalyticsRepository(conn), debate_id)
  events = [
    _event(e)
    for e in await SqliteTraceRepository(conn).list_for_debate(debate_id)
  ]
  records, searches = split_search(
    await SqliteCostRepository(conn).list_for_debate(debate_id)
  )
  rounds = await SqliteRoundRepository(conn).list_rounds(debate_id)
  logs = await SqliteRetrievalLogRepository(conn).list_for_debate(debate_id)
  commands = await SqliteModeratorCommandRepository(conn).list_for_debate(
    debate_id
  )
  failed = debate.status is DebateStatus.FAILED
  return {
    'schema_version': SCHEMA_VERSION,
    'kind': KIND,
    'generated_at': generated_at.isoformat(),
    'excluded': list(EXCLUDED),
    'correlation_keys': [
      'debate_id',
      'round_number',
      'intervention_id',
      'agent_id',
      'call_id',
      'command_id',
    ],
    'debate': _debate(debate),
    'rounds': [
      {
        'number': r.number,
        'status': r.status.value,
        'started_at': r.started_at.isoformat(),
        'ended_at': None if r.ended_at is None else r.ended_at.isoformat(),
      }
      for r in rounds
    ],
    'models': {
      'configured': debate.config.model or default_model,
      'used': [
        {
          'model': group.key,
          'provider': provider_of(group.key),
          'calls': group.usage.calls,
        }
        for group in group_usage(records, lambda r: r.model)
      ],
    },
    'events': events,
    'errors': {
      'debate_failure': {
        'status': debate.status.value,
        'reason': debate.status_reason,
      }
      if failed
      else None,
      'execution_failures': [
        e for e in events if e['kind'] == 'execution_failed'
      ],
      'failed_llm_calls': [
        _call(r) for r in records if r.outcome in _ERROR_OUTCOMES
      ],
      'failed_search_requests': [
        _search(r) for r in searches if r.outcome in _ERROR_OUTCOMES
      ],
    },
    # Expected cancellations, apart from the errors.
    'call_outcomes': {
      'llm_calls': _outcomes(records, _call),
      'search_requests': _outcomes(searches, _search),
    },
    'llm_calls': [_call(r) for r in records],
    # External web search requests (no tokens, never queries or results).
    'search_requests': [_search(r) for r in searches],
    'analytics': _jsonable(analytics),
    'retrieval': {
      # Hashes and counts only: a log holds no query or passage text.
      'logs': [e.model_dump(mode='json', exclude={'debate_id'}) for e in logs],
    },
    'coordination': {
      'decisions': [e for e in events if e['kind'] == 'speaker_selected'],
    },
    'moderator_commands': [_jsonable(c) for c in commands],
  }
