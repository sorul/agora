"""JSON-safe report of one round verification and its findings.

The same dictionary is the `round.verified` event payload and an entry of
the REST detail's `verifications`, so live and stored views never
diverge. Every finding carries its short reference (`ref`, `V-…`) and
its correction state (`resolution`: `open`, `acknowledged` or
`corrected`, with `resolved_by_intervention_id` and `resolved_at`),
its deterministic temporal review `flags` and, per evidence passage, the
document's `publication_date` / `document_version` when verified;
later changes arrive as `claim.resolved` events (`resolution_report`).
Money is a decimal string in euros (or `None` when unknown);
datetimes are ISO 8601 strings.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter

from agora.billing.models import format_eur
from agora.verification.models import (
  RoundVerification,
  VerificationAttempt,
  VerifiedClaim,
)

_DATETIME: TypeAdapter[datetime | None] = TypeAdapter(datetime | None)


def _iso(value: datetime | None) -> str | None:
  """Pydantic's JSON form, the same the REST responses use."""
  result = _DATETIME.dump_python(value, mode='json')
  return None if result is None else str(result)


def finding_report(item: VerifiedClaim) -> dict[str, Any]:
  """One claim with its verdict; verdict fields are `None` without one."""
  claim, verdict = item.claim, item.verdict
  return {
    'claim_id': claim.id,
    'ref': item.ref,
    'round_number': claim.round_number,
    'intervention_id': claim.intervention_id,
    'speaker_id': claim.speaker_id,
    'party_id': claim.party_id,
    'target_party_id': claim.target_party_id,
    'kind': claim.kind.value,
    'quote': claim.quote,
    'text': claim.text,
    'status': None if verdict is None else verdict.status.value,
    'explanation': None if verdict is None else verdict.explanation,
    'uncertainty': None if verdict is None else verdict.uncertainty.value,
    'flags': [] if verdict is None else [f.value for f in verdict.flags],
    'from_cache': False if verdict is None else verdict.from_cache,
    'verified_at': _iso(None if verdict is None else verdict.verified_at),
    'evidence': [
      e.model_dump(mode='json')
      for e in (() if verdict is None else verdict.evidence)
    ],
    'external_evidence': [
      e.model_dump(mode='json')
      for e in (() if verdict is None else verdict.external_evidence)
    ],
    'resolution': item.resolution.value,
    'resolved_by_intervention_id': item.resolved_by_intervention_id,
    'resolved_at': _iso(item.resolved_at),
  }


def resolution_report(item: VerifiedClaim) -> dict[str, Any]:
  """The `claim.resolved` event payload of a claim just resolved."""
  return {
    'claim_id': item.claim.id,
    'ref': item.ref,
    'round_number': item.claim.round_number,
    'speaker_id': item.claim.speaker_id,
    'resolution': item.resolution.value,
    'resolved_by_intervention_id': item.resolved_by_intervention_id,
    'resolved_at': _iso(item.resolved_at),
  }


def attempt_report(attempt: VerificationAttempt) -> dict[str, Any]:
  """One attempt of a round verification."""
  return {
    'attempt': attempt.attempt,
    'status': attempt.status.value,
    'error': attempt.error,
    'cost_eur': (
      None if attempt.cost_eur is None else format_eur(attempt.cost_eur)
    ),
    'started_at': _iso(attempt.started_at),
    'completed_at': _iso(attempt.completed_at),
  }


def round_report(
  verification: RoundVerification,
  claims: Sequence[VerifiedClaim],
  attempts: Sequence[VerificationAttempt] = (),
) -> dict[str, Any]:
  """The round state plus its findings in extraction order and its
  attempt history (empty for rounds verified before attempts existed and
  for `not_applicable` rounds)."""
  return {
    'round_number': verification.round_number,
    'status': verification.status.value,
    'attempt': verification.attempt,
    'model': verification.model,
    'error': verification.error,
    'claim_count': verification.claim_count,
    'cost_eur': (
      None
      if verification.cost_eur is None
      else format_eur(verification.cost_eur)
    ),
    'started_at': _iso(verification.started_at),
    'completed_at': _iso(verification.completed_at),
    'findings': [finding_report(c) for c in claims],
    'attempts': [attempt_report(a) for a in attempts],
  }
