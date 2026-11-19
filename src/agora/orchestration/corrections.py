"""Explicit corrections of contradicted claims (deterministic, no LLM).

A spokesperson corrects an own contradicted claim in natural language in
its visible text (a prompt rule; the wording is never machine-checked)
and declares it in the trailing metadata block of its output (see
`orchestration.correction_stream`): `tipo` `rectifica` → `corrected`,
`reconoce` → `acknowledged`. The speak path withholds the block from the
stream, so the audience and the persisted `content` see only the text.

`parse_metadata` validates the raw block once the stream ended normally
(a cancelled or abandoned generation is never parsed):

- the block, stripped and without one optional opening code fence
  (three backticks and an optional tag such as `json`) and one optional
  closing fence, must be exactly one strict JSON object with the single
  key `correcciones`, a list of at most `METADATA_MAX_ENTRIES` entries;
  anything else (malformed or truncated JSON, a duplicate key in any
  object, `NaN`/`Infinity`, another top-level shape or key, too many
  entries) gives no corrections at all;
- text after the JSON object (the sentinel was put mid-text) gives no
  corrections either and is logged as a warning; that text was already
  withheld from the stream like the rest of the block;
- each entry must be an object with exactly the keys `ref` (a claim
  reference, `V-` plus 6 to 64 hex digits, case-insensitive, normalized to
  lowercase digits) and `tipo` (`rectifica` | `reconoce`, exact); an
  invalid entry is skipped on its own (per-entry skip), the valid ones
  still count;
- duplicate entries count once, the strongest kind per reference wins.

Every rejection is logged; the visible text and the intervention are
never affected. A requested correction then only applies to a
`contradicted` claim of an earlier round of the same debate, whose
verification is `completed` and whose `speaker_id` is the intervention's
speaker; any other (unknown reference, another speaker's claim, an
`insufficient_evidence` claim, the current round) is ignored and logged.
Resolutions only move forward (`corrected` is final), the intervention is
never edited and silence never resolves anything.

The accepted corrections are planned (`plan_corrections`) from the
stored findings before the intervention is persisted. Each one is then
written as an `intervention_corrections` row (the intervention, the
claim, its reference and the kind) together with the claim's resolution
(`record_corrections`), in the same transaction as the intervention
itself: the turn and its corrections are stored together or not at all.
Only after that commit, and after `intervention.completed`, each moved
resolution is published as `claim.resolved` (see
`agora.orchestration.events`) with the intervention's id, then every row
stored for the intervention is announced as `correction.recorded`, also
when the resolution did not move (a repeated rectification), so live
clients show it without a reload (`announce_corrections`).

Legacy inline markers (`[RECTIFICO V-…]` / `[RECONOZCO V-…]`) in new
output are removed from the text but resolve nothing. Interventions
persisted before markers were filtered still hold them in `content`;
`parse_markers` reads that historical text (their claims were resolved
back then and are left as they are).
"""

import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from agora.debate.models import Intervention
from agora.orchestration.correction_stream import (
  ACKNOWLEDGE_MARKER,
  CORRECT_MARKER,
  MARKER,
  METADATA_KINDS,
  METADATA_MAX_ENTRIES,
  CorrectionMarker,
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
  'CORRECT_MARKER',
  'CorrectionMarker',
  'PlannedCorrection',
  'announce_corrections',
  'parse_markers',
  'parse_metadata',
  'plan_corrections',
  'record_corrections',
]

_REF = re.compile(r'[Vv]-([0-9a-fA-F]{6,64})')
_ENTRY_KEYS = frozenset({'ref', 'tipo'})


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


_OPENING_FENCE = re.compile(r'\A```[0-9A-Za-z]*')
_CLOSING_FENCE = '```'


def _reject(value: Any) -> Any:
  raise ValueError(f'non-standard JSON constant {value}')


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
  data = dict(pairs)
  if len(data) != len(pairs):
    raise ValueError('duplicate JSON object key')
  return data


_DECODER = json.JSONDecoder(
  parse_constant=_reject, object_pairs_hook=_unique_keys
)


def _unfenced(block: str) -> str:
  text = _OPENING_FENCE.sub('', block.strip(), count=1).strip()
  return text.removesuffix(_CLOSING_FENCE).strip()


def parse_metadata(block: str | None) -> list[CorrectionMarker]:
  """The corrections a raw metadata block declares (see the module
  docstring for the schema and the validation policy)."""
  if block is None:
    return []
  text = _unfenced(block)
  try:
    data, end = _DECODER.raw_decode(text)
  except ValueError:
    logger.warning('Correction metadata ignored: not valid strict JSON')
    return []
  if text[end:].strip():
    logger.warning(
      'Correction metadata ignored: text after the block (sentinel in '
      'mid-text; that text was dropped from the visible output)'
    )
    return []
  if not isinstance(data, dict) or set(data) != {'correcciones'}:
    logger.warning('Correction metadata ignored: unexpected shape')
    return []
  entries = data['correcciones']
  if not isinstance(entries, list) or len(entries) > METADATA_MAX_ENTRIES:
    logger.warning('Correction metadata ignored: invalid entry list')
    return []
  markers: list[CorrectionMarker] = []
  for position, entry in enumerate(entries):
    marker = _entry(entry)
    if marker is None:
      logger.info('Correction metadata entry %d ignored: invalid', position)
    else:
      markers.append(marker)
  return _strongest(markers)


def _entry(entry: object) -> CorrectionMarker | None:
  if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
    return None
  ref, kind = entry['ref'], entry['tipo']
  if not isinstance(ref, str) or not isinstance(kind, str):
    return None
  match = _REF.fullmatch(ref)
  resolution = METADATA_KINDS.get(kind)
  if match is None or resolution is None:
    return None
  return CorrectionMarker(f'V-{match.group(1).lower()}', resolution)


@dataclass(frozen=True)
class PlannedCorrection:
  """An accepted correction and the claim it resolves."""

  claim_id: str
  marker: CorrectionMarker


async def plan_corrections(
  repo: VerificationRepository,
  intervention: Intervention,
  requested: Sequence[CorrectionMarker],
) -> list[PlannedCorrection]:
  """The corrections `intervention` makes (`requested`: those its
  metadata block declared), validated against the stored findings. Read
  before the intervention's transaction opens; nothing is written."""
  corrections = _strongest(requested)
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
        'Debate %s: intervention %s correction of %s ignored (not an '
        'own contradicted claim of an earlier verified round)',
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
