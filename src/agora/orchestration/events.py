"""Debate events published by orchestration and streamed to clients.

Every event carries a per-debate, strictly increasing `seq` assigned by the
sink. It keeps increasing across process restarts (see
`EventSequenceStore`); gaps are allowed. Payloads are JSON-safe
dictionaries (money as decimal strings, datetimes as ISO 8601 strings) so
they can be sent over the wire as-is.

Event types and payload fields:

- `debate.status`: `status`, `reason` (or `None`), `message` (Spanish, or
  `None`).
- `round.started`: `round_number`; `resumed: true` when a resumed debate
  reopens a round it had started (no new round row).
- `round.completed`: `round_number`, `status` (`completed`|`cancelled`),
  `reason` (coordinator end reason, or `None`).
- `round.verified`: the round's fact-check state, published after it is
  persisted (see `agora.verification.report.round_report`):
  `round_number`, `status` (`completed`|`failed`|`paused`|`cancelled`|
  `not_applicable`), `model`, `error`, `claim_count`, `cost_eur`
  (decimal string or `None`), `started_at`, `completed_at` and
  `findings` (claims with their verdict and evidence passages).
- `claim.resolved`: a speaker's explicit marker in a persisted
  intervention changed the resolution of one of its earlier
  contradicted claims: `claim_id`, `ref` (`V-…`), `round_number` (of the
  claim), `speaker_id`, `resolution` (`acknowledged`|`corrected`),
  `resolved_by_intervention_id`, `resolved_at`. Published after the
  matching `intervention.completed`, with that intervention's id.
- `correction.recorded`: one `intervention_corrections` row was stored
  for an intervention (every accepted marker, also when the claim's
  resolution did not move, e.g. a repeated rectification):
  `intervention_id`, `claim_id`, `ref`, `kind`
  (`acknowledged`|`corrected`). Published after any `claim.resolved` of
  the same intervention, with its id; the row is also in later
  snapshots (`interventions[].corrections`), so clients dedupe by
  intervention and claim.
- `intervention.started`: `intervention_id`, `party_id`, `acronym`,
  `display_name`, `round_number`, `sequence`, `kind`, `reason`
  (coordinator selection reason), `addressed_by` (party id or `None`).
- `intervention.token`: `text`.
- `intervention.completed`: `intervention` (the persisted intervention,
  including `truncated`: cut at the word limit). Its `event_seq` is the
  envelope's `seq` and is not repeated in the payload. Moderator rows are
  announced the same way, with no `started`/`token` events before:
  `speaker_id` `moderator` and `kind` `moderator` (`message_kind`,
  `addressed_to`, `refers_to_intervention_id`) or `topic_change`
  (`content` is the new topic).
- `intervention.cancelled`: `reason` (`moderator_stop`,
  `server_shutdown`, `moderator_pause`, `moderator_message` when a
  moderator message cut the turn, or `web_search_retry` when the turn
  is generated again with web sources: a new `intervention.started` with
  the same id follows); the partial text is discarded.
- `cost.updated`: `total_eur`, `by_agent`, `remaining_eur`,
  `committed_eur` (the ledger total, or the live guard's spent plus
  reserved when higher: what `set_budget` must not go below),
  `max_cost_eur`, `actual_eur` (confirmed by provider usage) and
  `estimated_eur` (estimated, incomplete or pending calls) as decimal
  strings, plus `has_incomplete` (bool). `max_cost_eur` is the live
  limit, so it reflects a `set_budget` applied during the run.
- `budget.updated`: the moderator changed the cost limit (`set_budget`):
  `max_cost_eur` (new), `previous_eur`, `committed_eur` (ledger total,
  or the live guard's spent plus reserved when higher) and
  `remaining_eur` (`max_cost_eur - committed_eur`, never negative) as
  decimal strings, plus `command_id` (or `None`). The status does not
  change.
- `question.updated`: a directed moderator question was stored or
  changed status (see `agora.debate.questions`), published after the
  commit: `id`, `moderator_intervention_id`, `target_party`, `status`
  (`pending`|`answered`|`cancelled`|`unanswerable`),
  `response_intervention_id` (the answering turn, or `None`), `reason`
  (`debate_stopped`|`debate_failed`|`no_turns_left`, or `None`),
  `created_at`, `resolved_at` (or `None`). Creation publishes it with
  `pending` right after the moderator row's `intervention.completed`;
  an answer, right after the answering turn's `intervention.completed`
  (and its correction events); terminal outcomes, right after the
  terminal `debate.status`. The same entries are in later snapshots
  (`directed_questions`); clients replace by `id`.
- `challenge.created` / `challenge.resolved`: a direct challenge between
  parties (see `agora.debate.challenges`) was stored or changed status,
  published after the commit: `id`, `debate_id`, `source_intervention_id`,
  `source_agent_id`, `target_agent_id`, `target_intervention_id` (or
  `None`), `kind` (`challenge`|`question`|`clarification`|
  `reply_request`), `status` (`pending`|`answered`|`expired`|`dropped`),
  `round_number`, `resolved_by_intervention_id`, `resolved_round`,
  `reason` (`no_reply`|`topic_changed`|`debate_finished`|
  `repeated_answered`, or `None`), `created_at`,
  `resolved_at`. A turn's are published right after its
  `intervention.completed` (resolved first, then created), whose payload
  also lists the challenges it created (`challenges`: `id`,
  `target_agent_id`, `kind`); expiries right after `round.started`;
  drops right after the topic change's `intervention.completed`.
  Clients replace by `id`; `GET /debates/{id}/challenges` lists them.
  A challenge that repeats one already answered is `dropped`
  (`repeated_answered`) right after its turn's `intervention.flagged`.
- `intervention.flagged`: a persisted party turn was flagged for
  repetition (see `agora.debate.repetition`); diagnostic only, its text
  is never changed. Published after the turn's own events, one per flag:
  `id`, `kind` (`exact`|`near_duplicate`|`circular_exchange`|
  `repeated_challenge`), `speaker_id`, `compared_intervention_id`,
  `counterpart_id`, `challenge_id`, `after_topic_change`,
  `ngram_score`, `embedding_score` (or `None`), `reason`, `created_at`;
  `intervention_id` is the flagged turn's.
- `error`: `code`, `message` (Spanish).

Connection-only messages (`ConnectionMessageType`) are sent by the
WebSocket to one client, never through the sink, and carry `seq: null`
(except the snapshot, whose `seq` is its cursor):

- `debate.snapshot`: the persisted state on connect.
- `command.accepted`: `command_id`, `type`; sent to the sender after the
  command's effect is persisted (its `debate.status` events, if any, are
  published on the bus as usual).
- `command.rejected`: `command_id`, `type`, `code`, `message` (Spanish).
- `error` (with `seq: null`): a rejected message without `command_id`.
"""

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agora.shared.types import UtcDatetime, utc_now

EventType = Literal[
  'debate.status',
  'round.started',
  'round.completed',
  'round.verified',
  'claim.resolved',
  'correction.recorded',
  'intervention.started',
  'intervention.token',
  'intervention.completed',
  'intervention.cancelled',
  'cost.updated',
  'budget.updated',
  'question.updated',
  'challenge.created',
  'challenge.resolved',
  'intervention.flagged',
  'error',
]


ConnectionMessageType = Literal[
  'debate.snapshot',
  'command.accepted',
  'command.rejected',
  'error',
]


class DebateEvent(BaseModel):
  """One published event; `envelope()` is its wire representation."""

  model_config = ConfigDict(frozen=True)

  type: EventType
  debate_id: str
  intervention_id: str | None = None
  seq: int
  payload: dict[str, Any] = Field(default_factory=dict)
  created_at: UtcDatetime = Field(default_factory=utc_now)

  def envelope(self) -> dict[str, Any]:
    return {
      'type': self.type,
      'debate_id': self.debate_id,
      'intervention_id': self.intervention_id,
      'seq': self.seq,
      'payload': self.payload,
    }


class EventSink(Protocol):
  """Destination of debate events; assigns `seq` and returns the event."""

  async def publish(
    self,
    type: EventType,
    debate_id: str,
    payload: dict[str, Any],
    *,
    intervention_id: str | None = None,
  ) -> DebateEvent: ...


class EventSequenceStore(Protocol):
  """Durable high-water mark of the `seq` values handed out per debate.

  Sinks reserve blocks of sequence numbers ahead of use (hi/lo), so every
  `seq` ever emitted is at most the stored high water and a restarted
  process continues above it.
  """

  async def high_water(self, debate_id: str) -> int:
    """The highest reserved `seq` of the debate, 0 when none."""
    ...

  async def reserve(self, debate_id: str, count: int) -> int:
    """Atomically raise the high water by `count`; return the new value."""
    ...
