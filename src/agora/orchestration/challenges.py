"""Direct challenges on a debate run (see `agora.debate.challenges`).

Pure planning plus the event and trace payloads; the graph writes the
plan in the turn's transaction (`DebateContext.persist_intervention`)
and announces it after the commit:

- `plan_challenges`: from the mentions of a completed turn
  (`classify_mentions`), the challenges it creates (each linked to the
  target's latest party turn before it) and the pending ones it
  resolves (`resolution`).
- `resolution`: the turn of `speaker` answers the challenges addressed
  to it by the source of the oldest one plus every source it mentions,
  and consumes its own reply requests.
- `pending_for_coordinator`: the pending rows as coordinator state.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from agora.debate.challenges import Challenge
from agora.debate.models import Intervention
from agora.orchestration.coordinator import MentionScan, PendingChallenge
from agora.orchestration.events import EventSink, EventType


@dataclass(frozen=True)
class Resolution:
  """What one turn of a party settles among the pending challenges."""

  ids: tuple[int, ...] = ()
  # Source of the oldest challenge it answered (anti-loop counting).
  exchange_with: str | None = None
  # It consumed a reply request of the speaker.
  used_reply_request: bool = False


@dataclass(frozen=True)
class ChallengePlan:
  created: tuple[Challenge, ...] = ()
  resolution: Resolution = field(default_factory=Resolution)


def resolution(
  pending: Sequence[Challenge], speaker: str, mentioned: Iterable[str] = ()
) -> Resolution:
  owed = sorted(
    (
      c
      for c in pending
      if not c.is_reply_request and c.target_agent_id == speaker
    ),
    key=lambda c: c.id or 0,
  )
  requests = [
    c for c in pending if c.is_reply_request and c.source_agent_id == speaker
  ]
  exchange_with = owed[0].source_agent_id if owed else None
  sources = set(mentioned)
  if exchange_with is not None:
    sources.add(exchange_with)
  ids = [c.id for c in owed if c.source_agent_id in sources]
  ids += [c.id for c in requests]
  return Resolution(
    ids=tuple(sorted(i for i in ids if i is not None)),
    exchange_with=exchange_with,
    used_reply_request=bool(requests),
  )


def resolution_of(
  challenges: Sequence[Challenge], intervention_id: str
) -> Resolution:
  """The resolution a stored turn made (rebuilt from the table)."""
  answered = sorted(
    (c for c in challenges if c.resolved_by_intervention_id == intervention_id),
    key=lambda c: c.id or 0,
  )
  owed = [c for c in answered if not c.is_reply_request]
  return Resolution(
    ids=tuple(c.id for c in answered if c.id is not None),
    exchange_with=owed[0].source_agent_id if owed else None,
    used_reply_request=any(c.is_reply_request for c in answered),
  )


def plan_challenges(
  scan: MentionScan,
  *,
  intervention: Intervention,
  transcript: Sequence[Intervention],
  pending: Sequence[Challenge],
) -> ChallengePlan:
  latest: dict[str, str] = {}
  for row in transcript:
    if row.is_party_turn and row.sequence < intervention.sequence:
      latest[row.speaker_id] = row.id
  created = tuple(
    Challenge(
      debate_id=intervention.debate_id,
      source_intervention_id=intervention.id,
      source_agent_id=intervention.speaker_id,
      target_agent_id=intent.party_id,
      target_intervention_id=latest.get(intent.party_id),
      kind=intent.kind,
      round_number=intervention.round_number,
      created_at=intervention.created_at,
    )
    for intent in scan.intents
  )
  return ChallengePlan(
    created=created,
    resolution=resolution(pending, intervention.speaker_id, scan.addressed),
  )


def pending_for_coordinator(
  pending: Sequence[Challenge],
) -> tuple[PendingChallenge, ...]:
  return tuple(
    PendingChallenge(
      id=c.id,
      source=c.source_agent_id,
      target=c.target_agent_id,
      kind=c.kind,
      round_number=c.round_number,
    )
    for c in pending
    if c.id is not None
  )


def challenge_payload(challenge: Challenge) -> dict[str, Any]:
  """The `challenge.created` / `challenge.resolved` event payload."""
  return challenge.model_dump(mode='json')


def challenge_ref(challenge: Challenge) -> dict[str, Any]:
  """A challenge as listed in `intervention.completed`."""
  return {
    'id': challenge.id,
    'target_agent_id': challenge.target_agent_id,
    'kind': challenge.kind,
  }


async def publish_challenges(
  sink: EventSink, type: EventType, challenges: Iterable[Challenge]
) -> None:
  for challenge in challenges:
    await sink.publish(
      type,
      challenge.debate_id,
      challenge_payload(challenge),
      intervention_id=challenge.resolved_by_intervention_id
      if type == 'challenge.resolved'
      else challenge.source_intervention_id,
    )


def trace_payload(event: str, challenge: Challenge) -> dict[str, Any]:
  return {
    'event': event,
    'challenge_id': challenge.id,
    'kind': challenge.kind,
    'source': challenge.source_agent_id,
    'target': challenge.target_agent_id,
    'status': challenge.status.value,
    'reason': challenge.reason,
  }
