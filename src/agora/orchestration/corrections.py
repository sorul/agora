"""Explicit corrections of contradicted claims (deterministic, no LLM).

After an intervention is persisted, `apply_corrections` reads its
markers: `[RECTIFICO V-xxxxxx]` marks the referenced claim `corrected`,
`[RECONOZCO V-xxxxxx]` marks it `acknowledged` (case-insensitive, spaces
tolerated inside the brackets). A marker only applies to a
`contradicted` claim of an earlier round of the same debate, whose
verification is `completed` and whose `speaker_id` is the intervention's
speaker; any other marker (unknown reference, another speaker's claim,
an `insufficient_evidence` claim, the current round) is ignored and
logged. Resolutions only move forward (`corrected` is final), the
intervention is never edited and silence never resolves anything.

Each change is persisted, then published as `claim.resolved` (see
`agora.orchestration.events`) with the intervention's id.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

from agora.debate.models import Intervention
from agora.orchestration.events import EventSink
from agora.shared.types import utc_now
from agora.verification.models import (
  RESOLUTION_RANK,
  ClaimResolution,
)
from agora.verification.ports import VerificationRepository
from agora.verification.report import resolution_report

logger = logging.getLogger(__name__)

CORRECT_MARKER = 'RECTIFICO'
ACKNOWLEDGE_MARKER = 'RECONOZCO'
_MARKER = re.compile(
  r'\[\s*(RECTIFICO|RECONOZCO)\s+V\s*-\s*([0-9a-f]{6,64})\s*\]',
  re.IGNORECASE,
)
_RESOLUTIONS = {
  CORRECT_MARKER: ClaimResolution.CORRECTED,
  ACKNOWLEDGE_MARKER: ClaimResolution.ACKNOWLEDGED,
}


@dataclass(frozen=True)
class CorrectionMarker:
  ref: str
  resolution: ClaimResolution


def parse_markers(text: str) -> list[CorrectionMarker]:
  """The markers in `text`, one per reference (the strongest one wins),
  in order of first appearance."""
  found: dict[str, ClaimResolution] = {}
  for verb, digits in _MARKER.findall(text):
    ref = f'V-{digits.lower()}'
    resolution = _RESOLUTIONS[verb.upper()]
    current = found.get(ref)
    if (
      current is None or RESOLUTION_RANK[resolution] > RESOLUTION_RANK[current]
    ):
      found[ref] = resolution
  return [CorrectionMarker(ref, r) for ref, r in found.items()]


async def apply_corrections(
  repo: VerificationRepository,
  sink: EventSink,
  intervention: Intervention,
) -> list[dict[str, Any]]:
  """Resolve the claims `intervention` explicitly corrects or
  acknowledges; the published `claim.resolved` payloads."""
  markers = parse_markers(intervention.content)
  if not markers:
    return []
  candidates = await repo.list_feedback_candidates(
    intervention.debate_id, before_round=intervention.round_number
  )
  by_ref = {c.ref: c for c in candidates if c.contradicted}
  published: list[dict[str, Any]] = []
  for marker in markers:
    claim = by_ref.get(marker.ref)
    if claim is None or claim.claim.speaker_id != intervention.speaker_id:
      logger.info(
        'Debate %s: intervention %s marker for %s ignored',
        intervention.debate_id,
        intervention.id,
        marker.ref,
      )
      continue
    updated = await repo.resolve_claim(
      claim.claim.id,
      marker.resolution,
      intervention_id=intervention.id,
      resolved_at=utc_now(),
    )
    if updated is None:
      continue
    payload = resolution_report(updated)
    await sink.publish(
      'claim.resolved',
      intervention.debate_id,
      payload,
      intervention_id=intervention.id,
    )
    published.append(payload)
  return published
