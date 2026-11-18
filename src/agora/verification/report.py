"""JSON-safe report of one round verification and its findings.

The same dictionary is the `round.verified` event payload and an entry of
the REST detail's `verifications`, so live and stored views never
diverge. Money is a decimal string in euros (or `None` when unknown);
datetimes are ISO 8601 strings.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter

from agora.billing.models import format_eur
from agora.verification.models import RoundVerification, VerifiedClaim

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
    'from_cache': False if verdict is None else verdict.from_cache,
    'verified_at': _iso(None if verdict is None else verdict.verified_at),
    'evidence': [
      e.model_dump(mode='json')
      for e in (() if verdict is None else verdict.evidence)
    ],
  }


def round_report(
  verification: RoundVerification, claims: Sequence[VerifiedClaim]
) -> dict[str, Any]:
  """The round state plus its findings in extraction order."""
  return {
    'round_number': verification.round_number,
    'status': verification.status.value,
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
  }
