"""Explicit corrections of contradicted claims (deterministic, no LLM).

A spokesperson resolves an own contradicted claim with an internal
marker, `[RECTIFICO V-xxxxxx]` (→ `corrected`) or `[RECONOZCO V-xxxxxx]`
(→ `acknowledged`), written right before a natural-language sentence
that says so. The speak path removes the markers from the stream (see
`orchestration.correction_stream`), so the audience and the persisted
`content` see only that sentence; the extracted markers, with their
offsets in the visible text, drive `apply_corrections`.

A marker counts only when the sentence it stands in (the visible text
from the previous sentence end to the next one; a marker right at a
boundary belongs to the following sentence) contains explicit wording,
matched as whole words after case and accent folding:

- `corrected` needs rectifying wording (`RECTIFY_WORDING`: «rectifico»,
  «corrijo», «me corrijo», «retiro», «me equivoqué», «no es correcto lo
  que dije»…);
- `acknowledged` accepts acknowledging wording (`ACKNOWLEDGE_WORDING`:
  «reconozco», «admito», «acepto que»…) or rectifying wording (a
  rectification also acknowledges).

A marker without such wording is ignored and logged. Among the counted
markers the strongest per reference wins. It then only applies to a
`contradicted` claim of an earlier round of the same debate, whose
verification is `completed` and whose `speaker_id` is the intervention's
speaker; any other (unknown reference, another speaker's claim, an
`insufficient_evidence` claim, the current round) is ignored and logged.
Resolutions only move forward (`corrected` is final), the intervention is
never edited and silence never resolves anything.

The accepted markers are planned (`plan_corrections`) from the stored
findings before the intervention is persisted. Each one is then written
as an `intervention_corrections` row (the intervention, the claim, its
reference and the kind) together with the claim's resolution
(`record_corrections`), in the same transaction as the intervention
itself: the turn and its corrections are stored together or not at all.
Only after that commit, and after `intervention.completed`, each moved
resolution is published as `claim.resolved` (see
`agora.orchestration.events`) with the intervention's id, then every row
stored for the intervention is announced as `correction.recorded`, also
when the resolution did not move (a repeated rectification), so live
clients show it without a reload (`announce_corrections`).

Interventions persisted before the markers were filtered still hold them
in `content`; `parse_markers` reads that historical text (their claims
were resolved back then and are left as they are).
"""

import logging
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from agora.debate.models import Intervention
from agora.orchestration.correction_stream import (
  ACKNOWLEDGE_MARKER,
  CORRECT_MARKER,
  MARKER,
  CorrectionMarker,
  PositionedMarker,
  marker_of,
)
from agora.orchestration.events import EventSink
from agora.shared.types import utc_now
from agora.verification.models import (
  RESOLUTION_RANK,
  ClaimResolution,
)
from agora.verification.ports import VerificationRepository
from agora.verification.report import resolution_report

logger = logging.getLogger(__name__)

__all__ = [
  'ACKNOWLEDGE_MARKER',
  'ACKNOWLEDGE_WORDING',
  'CORRECT_MARKER',
  'RECTIFY_WORDING',
  'CorrectionMarker',
  'PlannedCorrection',
  'announce_corrections',
  'parse_markers',
  'plan_corrections',
  'record_corrections',
  'select_corrections',
]

# Folded (lowercase, no accents) phrases; spaces match any whitespace.
RECTIFY_WORDING = (
  'rectifico',
  'rectificar',
  'corrijo',
  'corregir',
  'retiro',
  'me equivoque',
  'me he equivocado',
  'estaba equivocado',
  'estaba equivocada',
  'no es correcto lo que dije',
  'no era correcto',
  'no es cierto lo que dije',
)
ACKNOWLEDGE_WORDING = (
  'reconozco',
  'admito',
  'acepto que',
)


def _lexicon(phrases: Sequence[str]) -> re.Pattern[str]:
  body = '|'.join(
    r'\s+'.join(re.escape(w) for w in phrase.split()) for phrase in phrases
  )
  return re.compile(rf'(?<!\w)(?:{body})(?!\w)')


_RECTIFY = _lexicon(RECTIFY_WORDING)
_ACKNOWLEDGE = _lexicon(ACKNOWLEDGE_WORDING)
_SENTENCE_END = re.compile(r'[.!?…]+(?=\s|$)|\n')


def parse_markers(text: str) -> list[CorrectionMarker]:
  """The markers in `text`, one per reference (the strongest one wins),
  in order of first appearance. For historical content only: new
  interventions never contain markers."""
  return _strongest(
    marker_of(verb, digits) for verb, digits in MARKER.findall(text)
  )


def _strongest(markers: Iterable[CorrectionMarker]) -> list[CorrectionMarker]:
  found: dict[str, ClaimResolution] = {}
  for marker in markers:
    current = found.get(marker.ref)
    if (
      current is None
      or RESOLUTION_RANK[marker.resolution] > RESOLUTION_RANK[current]
    ):
      found[marker.ref] = marker.resolution
  return [CorrectionMarker(ref, r) for ref, r in found.items()]


def _fold(text: str) -> str:
  decomposed = unicodedata.normalize('NFKD', text)
  return ''.join(
    c for c in decomposed if not unicodedata.combining(c)
  ).casefold()


def marker_sentence(content: str, offset: int) -> str:
  """The visible sentence a marker at `offset` stands in."""
  start = 0
  for match in _SENTENCE_END.finditer(content[:offset]):
    start = match.end()
  end_match = _SENTENCE_END.search(content, offset)
  end = len(content) if end_match is None else end_match.end()
  return content[start:end].strip()


def has_wording(sentence: str, resolution: ClaimResolution) -> bool:
  folded = _fold(sentence)
  if _RECTIFY.search(folded):
    return True
  return resolution is ClaimResolution.ACKNOWLEDGED and bool(
    _ACKNOWLEDGE.search(folded)
  )


def select_corrections(
  content: str, markers: Sequence[PositionedMarker]
) -> list[CorrectionMarker]:
  """The markers of a visible `content` backed by explicit wording, one
  per reference (the strongest wins), in order of first appearance."""
  backed: list[CorrectionMarker] = []
  for marker in markers:
    sentence = marker_sentence(content, marker.offset)
    if has_wording(sentence, marker.resolution):
      backed.append(CorrectionMarker(marker.ref, marker.resolution))
    else:
      logger.info(
        'Correction marker for %s ignored: no explicit %s wording',
        marker.ref,
        marker.resolution.value,
      )
  return _strongest(backed)


@dataclass(frozen=True)
class PlannedCorrection:
  """An accepted marker and the claim it resolves."""

  claim_id: str
  marker: CorrectionMarker


async def plan_corrections(
  repo: VerificationRepository,
  intervention: Intervention,
  markers: Sequence[PositionedMarker],
) -> list[PlannedCorrection]:
  """The corrections `intervention` makes (`markers`: those its stream
  carried), validated against the stored findings. Read before the
  intervention's transaction opens; nothing is written."""
  corrections = select_corrections(intervention.content, markers)
  if not corrections:
    return []
  candidates = await repo.list_feedback_candidates(
    intervention.debate_id, before_round=intervention.round_number
  )
  by_ref = {c.ref: c for c in candidates if c.contradicted}
  planned: list[PlannedCorrection] = []
  for marker in corrections:
    claim = by_ref.get(marker.ref)
    if claim is None or claim.claim.speaker_id != intervention.speaker_id:
      logger.info(
        'Debate %s: intervention %s marker for %s ignored',
        intervention.debate_id,
        intervention.id,
        marker.ref,
      )
      continue
    planned.append(PlannedCorrection(claim.claim.id, marker))
  return planned


async def record_corrections(
  repo: VerificationRepository,
  intervention: Intervention,
  planned: Sequence[PlannedCorrection],
) -> list[str]:
  """Write the planned correction rows and resolution moves without
  committing (inside the intervention's transaction); the ids of the
  claims whose resolution moved, in plan order."""
  moved: list[str] = []
  for item in planned:
    if await repo.record_correction(
      item.claim_id,
      item.marker.resolution,
      intervention_id=intervention.id,
      ref=item.marker.ref,
      resolved_at=utc_now(),
    ):
      moved.append(item.claim_id)
  return moved


async def announce_corrections(
  repo: VerificationRepository,
  sink: EventSink,
  intervention: Intervention,
  planned: Sequence[PlannedCorrection],
  moved: Sequence[str],
) -> list[dict[str, Any]]:
  """After the commit: one `claim.resolved` per moved claim, then one
  `correction.recorded` per stored row of the intervention; the
  published `claim.resolved` payloads."""
  if not planned:
    return []
  published: list[dict[str, Any]] = []
  if moved:
    claims = {
      c.claim.id: c for c in await repo.list_claims(intervention.debate_id)
    }
    for claim_id in moved:
      payload = resolution_report(claims[claim_id])
      await sink.publish(
        'claim.resolved',
        intervention.debate_id,
        payload,
        intervention_id=intervention.id,
      )
      published.append(payload)
  await _announce_recorded(repo, sink, intervention)
  return published


async def _announce_recorded(
  repo: VerificationRepository, sink: EventSink, intervention: Intervention
) -> None:
  """One `correction.recorded` per stored row of `intervention` (read
  back, so only what was actually persisted is announced)."""
  for row in await repo.list_corrections(intervention.debate_id):
    if row.intervention_id != intervention.id:
      continue
    await sink.publish(
      'correction.recorded',
      intervention.debate_id,
      {
        'intervention_id': row.intervention_id,
        'claim_id': row.claim_id,
        'ref': row.ref,
        'kind': row.kind.value,
      },
      intervention_id=intervention.id,
    )
