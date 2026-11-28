"""Dynamic debate graph.

`initialize → select_speaker → (speak → select_speaker)* → end_round →
fact_check → select_speaker …`: the graph has no finish node, the debate
ends only through `stop` or its budget. The deterministic coordinator
decides each turn; only a real balance tie may be broken by the hybrid
coordinator's LLM, asked outside the transcript lock (see
`orchestration.hybrid_coordinator`). Nodes close over a `DebateContext`
holding the runtime dependencies (repositories, the metered LLM client,
the event sink, the fact-check stage), so the graph state itself stays
JSON-only and checkpointable under thread id = debate id.

Every status change is persisted first and published afterwards. The
intervention being generated is mirrored in `DebateContext.live` so late
subscribers can see its partial text; that partial text is never
persisted. `live` is always updated right *after* the matching event is
published (see `EventBus`), so a snapshot's cursor and live text agree.
`DebateContext.lives` holds every intervention being streamed, keyed by
id: several while a batch of parallel openings streams (see
`orchestration.parallel_openings`); `live` is the first of them.

The word limit is enforced while streaming: a `CorrectionStream` first
withholds the trailing correction metadata block and removes legacy
inline markers from the deltas, then a `WordLimiter` cuts the visible
text, so no token beyond the last allowed visible word is ever published
(metadata never counts as words). The stream is closed as soon as the
next word starts (the intervention is then marked `truncated`), unless
the speaker has own contradicted claims it may still declare corrected
(not yet `corrected`, which is final):
then the stream is read to its end, discarding the extra visible text,
so a block sent after the limit is still captured, and `max_tokens`
reserves room for that block (`metadata_token_allowance`). Whatever the
filters still buffer when the visible text ends is flushed as text; a
cancelled turn drops it with the rest of its partial text. The
persisted content is exactly the published text. `max_tokens` keeps
some headroom over the word limit so providers rarely cut a word in
half.

The speak node first retrieves evidence for the turn
(see `orchestration.grounding`), renders it into the documentary prompt
and, after streaming, validates the cited `[Fn]` markers before the
intervention is persisted; retrieval failures mean "no evidence", never
a failed debate. In a web search debate (`DebateContext.search` set) a
turn whose local evidence is insufficient also gets external sources
(`[Wn]`, see `orchestration.grounding`); a failed search leaves it with
its local evidence only.

The `fact_check` node verifies every finished round, the last one
included, before the next round starts (see
`orchestration.fact_check`). A failed verification raises
`VerificationAwaitingDecision` out of the graph instead of advancing: the
runner leaves the debate `awaiting_verification`, and once the moderator
retries or skips it a new run starts at the next round (`start_round`).
A moderator resume after a pause (or an interruption) mid-round sets
`resume_round`: `initialize` reopens that round and replays its persisted
interventions instead of starting a new one, so completed turns are
never regenerated.
Every later prompt carries the bounded, cumulative findings of all the
earlier rounds whose verification completed (see
`orchestration.feedback`); a round whose verification failed, was
skipped or did not apply gives none. The corrections an intervention's
metadata block declares (never shown nor persisted; parsed only when the
stream was read to its end) resolve the speaker's earlier contradicted
claims (see `orchestration.corrections`; the wording of the visible
text decides nothing): the intervention, its citations and those
corrections are written in one short transaction (`DebateContext.
transactions`, opened after the stream ended), and announced only after
it commits — `intervention.completed` first, then `claim.resolved` and
`correction.recorded`. A failure or a cancellation before the commit
leaves none of them.

Moderator input lives in the transcript (see `agora.debate.moderation`):
`select_speaker` reads it under `DebateContext.transcript_lock`, with
the pending directed questions (`DebateContext.questions`, see
`orchestration.directed_questions`), and derives `moderator_directive`
(the target of the latest pending question whose target is still under
its per-round cap speaks next, through `ModeratorPriorityRule`; a
question whose target is at its cap waits for the next round; older
questions surface once it is answered) and the next free sequence; an
end-of-round decision sets `round_ending`, so a question stored from
then on cannot count on that round's turns; `speak` builds its
memory from the rows before its own sequence (see
`orchestration.memory`: current topic, recent turns favoring those after
a topic change, moderator messages) and fixes, with the prompt, the one
pending question of the speaker it presents and answers: it is marked
`answered` in the intervention's transaction and announced
(`question.updated`) after its correction events. While a speaker is
selected and until its intervention is persisted, `turn_sequence` holds
the sequence reserved for it, so moderator rows written meanwhile are
placed after it (see `DebateRunner.moderate`).
"""

import asyncio
import contextlib
import dataclasses
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Literal
from uuid import uuid4

from langgraph.graph import START, StateGraph

from agora.billing.budget import BudgetExceededError, BudgetGuard
from agora.billing.metered import call_end_reason
from agora.billing.models import CallEndReason
from agora.debate.challenges import Challenge, ChallengeStatus
from agora.debate.models import (
  Debate,
  DebateStatus,
  Intervention,
  InterventionKind,
)
from agora.debate.moderation import current_topic, pending_directive
from agora.debate.ports import (
  ChallengeRepository,
  DebateRepository,
  DirectedQuestionRepository,
  RoundRepository,
  UnitOfWork,
)
from agora.debate.questions import DirectedQuestion
from agora.debate.repetition import (
  REPEATED_ANSWERED_REASON,
  RepetitionFlag,
)
from agora.knowledge.cache import RetrievalCache
from agora.knowledge.ports import RetrievalLogRepository
from agora.llm.catalog import (
  FAKE_PROFILE,
  ModelProfile,
  intervention_max_tokens,
)
from agora.llm.ports import (
  ChatMessage,
  LLMClient,
  LLMRequest,
  StreamCompleted,
  StreamEvent,
)
from agora.observability import (
  TraceKind,
  TraceRecorder,
  bind_log_context,
)
from agora.orchestration.challenges import (
  ChallengePlan,
  challenge_ref,
  pending_for_coordinator,
  plan_challenges,
  publish_challenges,
  resolution_of,
  trace_payload,
)
from agora.orchestration.coordinator import (
  Ambiguity,
  CoordinatorState,
  EndRound,
  Explanation,
  ParticipantRef,
  SignalContext,
  SpeakerSelected,
  apply_repetition,
  classify_mentions,
  detect_ambiguity,
  explain,
  may_be_ambiguous,
  record_turn,
  start_round,
)
from agora.orchestration.correction_stream import (
  CorrectionMarker,
  CorrectionStream,
  metadata_token_allowance,
)
from agora.orchestration.corrections import (
  PlannedCorrection,
  announce_corrections,
  parse_metadata,
  plan_corrections,
  record_corrections,
)
from agora.orchestration.directed_questions import (
  directive_question,
  publish_question,
  question_for_turn,
)
from agora.orchestration.events import EventSink
from agora.orchestration.fact_check import RoundFactCheckStage
from agora.orchestration.grounding import (
  EvidencePassage,
  ExternalPassage,
  RetrievalProvider,
  WebSearch,
  build_retrieval_query,
  build_web_query,
  declares_missing_evidence,
  latest_moderator_prompt,
  retrieve_evidence,
  search_external,
  validate_citations,
)
from agora.orchestration.hybrid_coordinator import (
  CoordinatorOutcome,
  HybridCoordination,
  build_brief,
  resolve_ambiguity,
)
from agora.orchestration.memory import (
  DERIVE,
  DeriveDirected,
  select_turn_memory,
)
from agora.orchestration.memory_keeper import MemoryDigest, MemoryKeeper
from agora.orchestration.parallel_openings import (
  BatchHolds,
  log_batch,
  opening_batch,
)
from agora.orchestration.prompts import (
  DISCUSSED_LIMIT,
  ChallengeNote,
  TurnContext,
  build_documentary_messages,
  challenge_excerpt,
  discussed_line,
)
from agora.orchestration.repetition import (
  RepetitionDetection,
  TurnFacts,
  check_repetition,
  flag_payload,
)
from agora.orchestration.state import DebateGraphState
from agora.personas.models import Participant
from agora.verification.models import (
  ClaimResolution,
  VerificationStatus,
  VerifiedClaim,
)
from agora.verification.ports import DocumentLookup

logger = logging.getLogger(__name__)

# `intervention.cancelled` reason of a parallel opening whose call failed.
OPENING_FAILED_REASON = 'execution_failed'
# `intervention.cancelled` reason of a turn discarded to be generated
# again with web sources (its speaker declared missing local evidence).
WEB_SEARCH_RETRY_REASON = 'web_search_retry'


class AutoPause(Exception):
  """Raised between turns to pause the debate after a party intervention
  (`pause_after_each_intervention`); the runner maps it to status
  `paused` with reason `auto_pause`, like a budget refusal."""


@dataclass
class LiveIntervention:
  """The intervention currently being streamed (in memory only)."""

  intervention_id: str
  party_id: str
  acronym: str
  display_name: str
  round_number: int
  sequence: int
  kind: InterventionKind
  reason: str
  addressed_by: str | None
  text: str = ''
  # The hybrid coordinator's short reason (`balance_llm` turns only).
  note: str | None = None

  def started_payload(self) -> dict[str, Any]:
    return {
      'intervention_id': self.intervention_id,
      'party_id': self.party_id,
      'acronym': self.acronym,
      'display_name': self.display_name,
      'round_number': self.round_number,
      'sequence': self.sequence,
      'kind': self.kind.value,
      'reason': self.reason,
      'addressed_by': self.addressed_by,
      **({} if self.note is None else {'selection_note': self.note}),
    }


@dataclass
class DebateContext:
  """Runtime dependencies and in-memory progress of one debate run."""

  debate: Debate
  participants: Sequence[Participant]
  debates: DebateRepository
  rounds: RoundRepository
  # Groups an intervention with its corrections (one connection).
  transactions: UnitOfWork
  llm: LLMClient
  sink: EventSink
  # The debate's model: every speaker uses it (`Spokesperson.model` is
  # ignored); `model_profile` gives its reasoning effort and headroom.
  default_model: str
  words_to_tokens: Decimal
  max_tokens_headroom: Decimal = Decimal('1.25')
  model_profile: ModelProfile = FAKE_PROFILE
  retrieval: RetrievalProvider | None = None
  retrieval_logs: RetrievalLogRepository | None = None
  # Repeated queries of this run (identical passages, one search).
  retrieval_cache: RetrievalCache | None = None
  documents: DocumentLookup | None = None
  fact_check: RoundFactCheckStage | None = None
  # The guard behind `llm`, so `set_budget` can change the live limit.
  budget: BudgetGuard | None = None
  # Directed questions (same connection as `debates`); without it the
  # directive is derived from the transcript and nothing is answered.
  questions: DirectedQuestionRepository | None = None
  # Direct challenges (same connection as `debates`); without it the
  # coordinator keeps the Phase 1 per-round pending replies.
  challenges: ChallengeRepository | None = None
  challenge_expiry_rounds: int = 2
  max_pair_exchanges: int = 2
  # Hybrid coordinator (LLM on real balance ties); `None` keeps the
  # coordinator purely deterministic and detects no ambiguity.
  hybrid: HybridCoordination | None = None
  # Hybrid memory summaries (`orchestration.memory_keeper`); `None`, or
  # `memory_summary_enabled` off, keeps the recent window only.
  memory: MemoryKeeper | None = None
  # The interventions being streamed, by intervention id: one turn at a
  # time, or every opener of a parallel openings batch.
  lives: dict[str, LiveIntervention] = field(default_factory=dict)
  # At most this many openings stream at once (`parallel_openings`).
  max_parallel_llm_calls: int = 3
  # Set once this run tried (or refused) a parallel openings batch: a
  # run tries at most one, so a failed opener never loops.
  opening_batch_attempted: bool = False
  # Set once a party turn (or the openings batch) of this run is stored;
  # the next speaker selection then pauses the debate and clears it. Never
  # persisted, so a resumed run starts clear and cannot re-pause at once.
  auto_pause_due: bool = False
  # Serializes the writes on the run connection while several calls run
  # at once: a batch's persistence and the ledger writes (see
  # `SqliteCostRepository`), so no write lands in another's transaction.
  write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
  open_round: int | None = None
  status: DebateStatus = DebateStatus.CREATED
  # Set once this run persisted its first status change.
  status_persisted: asyncio.Event = field(default_factory=asyncio.Event)
  # Serializes moderator rows written during the run with the graph's
  # choice of the next sequence (see the module doc).
  transcript_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
  # The sequence reserved for the selected speaker, until it is persisted.
  turn_sequence: int | None = None
  # Set (under `transcript_lock`) once the coordinator decided to end the
  # open round; cleared when the next round starts or one is reopened.
  round_ending: bool = False
  # Set by a moderator `end_round` that cut this run: the next speaker
  # selection of the open round ends it (reason `moderator_ended`) and
  # clears it. Never persisted; a new round clears it.
  end_round_requested: bool = False
  # Diagnostic trace (fail-safe, its own connection); `None` records none.
  trace: TraceRecorder | None = None
  # Repetition detection after each turn (`orchestration.repetition`);
  # `None` checks nothing.
  repetition: RepetitionDetection | None = None
  # The run's web search (`search.service.ExternalSearchService`), only
  # when the capability and the debate's `web_search_enabled` are on;
  # `None` means no search object and no path to the web.
  search: WebSearch | None = None
  by_party: dict[str, Participant] = field(init=False)

  def __post_init__(self) -> None:
    self.by_party = {p.party.id: p for p in self.participants}

  @property
  def debate_id(self) -> str:
    return self.debate.id

  @property
  def live(self) -> LiveIntervention | None:
    """The first intervention being streamed (lowest sequence), if any;
    see `lives` for all of them."""
    return min(self.lives.values(), key=_by_sequence, default=None)

  @live.setter
  def live(self, value: LiveIntervention | None) -> None:
    self.lives = {} if value is None else {value.intervention_id: value}

  def take_lives(self) -> list[LiveIntervention]:
    """Remove and return every live intervention, by sequence."""
    lives = sorted(self.lives.values(), key=_by_sequence)
    self.lives = {}
    return lives

  async def record_trace(
    self,
    kind: TraceKind,
    *,
    round_number: int | None = None,
    intervention_id: str | None = None,
    agent_id: str | None = None,
    payload: dict[str, Any] | None = None,
  ) -> None:
    """Record a diagnostic event; never raises (see `TraceRecorder`)."""
    if self.trace is None:
      return
    await self.trace.record(
      self.debate_id,
      kind,
      round_number=round_number,
      intervention_id=intervention_id,
      agent_id=agent_id,
      payload=payload,
    )

  async def set_status(
    self,
    status: DebateStatus,
    *,
    reason: str | None = None,
    message: str | None = None,
  ) -> None:
    """Persist the status, then publish it.

    The repository enforces the lifecycle table: an invalid move raises
    `InvalidStatusTransitionError` before anything is published. A
    terminal status settles the pending directed questions in the same
    commit; they are announced (`question.updated`) after the status.
    `finished` also expires the pending challenges in that commit
    (reason `debate_finished`), announced last (`challenge.resolved`).
    """
    finishing: set[int] = set()
    if status is DebateStatus.FINISHED and self.challenges is not None:
      pending = await self.challenges.pending(self.debate_id)
      finishing = {c.id for c in pending if c.id is not None}
    settled = await self.debates.update_status(
      self.debate_id, status, reason=reason
    )
    self.status = status
    self.status_persisted.set()
    await self.sink.publish(
      'debate.status',
      self.debate_id,
      {'status': status.value, 'reason': reason, 'message': message},
    )
    for question in settled:
      await publish_question(self.sink, question)
    if finishing and self.challenges is not None:
      expired = [
        c
        for c in await self.challenges.list_for_debate(self.debate_id)
        if c.id in finishing and c.status is ChallengeStatus.EXPIRED
      ]
      await self.announce_challenges(expired, 'resolved')

  async def feedback_candidates(
    self, round_number: int
  ) -> tuple[VerifiedClaim, ...]:
    """Findings of every round before `round_number` whose verification
    completed (the prompt builders select and bound them)."""
    if self.fact_check is None or round_number <= 1:
      return ()
    repo = self.fact_check.verifications
    return tuple(
      await repo.list_feedback_candidates(
        self.debate_id, before_round=round_number
      )
    )

  async def persist_intervention(
    self,
    intervention: Intervention,
    requested: Sequence[CorrectionMarker] = (),
    *,
    answers: int | None = None,
    challenges: ChallengePlan | None = None,
  ) -> None:
    """Store the intervention and the corrections it makes
    (`requested`: those its metadata block declared, already withheld
    from it) in one transaction, then announce them. `answers` is the
    id of the directed question presented in the turn's prompt: it is
    marked answered by this intervention in the same transaction (only
    if still pending) and announced after the corrections. `challenges`
    are stored (created ones) and marked answered (resolved ones, only
    if still pending) in the same transaction, and announced last.

    A cancellation that arrives while the commit is pending surfaces
    once it has settled (see `transaction`). If the turn was stored
    anyway, it and its corrections are announced as after a normal
    commit before the cancellation propagates, so a stored turn is
    never reported as cancelled nor its corrections left silent."""
    planned: list[PlannedCorrection] = []
    if self.fact_check is not None and requested:
      planned = await plan_corrections(
        self.fact_check.verifications, intervention, requested
      )
    moved: list[str] = []
    answered: DirectedQuestion | None = None
    settled = _Settled()
    try:
      async with self.transactions.transaction():
        await self.debates.insert_intervention(intervention)
        if self.fact_check is not None and planned:
          moved = await record_corrections(
            self.fact_check.verifications, intervention, planned
          )
        if self.questions is not None and answers is not None:
          answered = await self.questions.answer(
            answers,
            intervention.id,
            debate_id=self.debate_id,
            speaker=intervention.speaker_id,
          )
        if self.challenges is not None and challenges is not None:
          settled = await _write_challenges(
            self.challenges, intervention, challenges
          )
    except asyncio.CancelledError:
      # The cancellation wins over any failure to read or announce: the
      # runner's `_close_live` then reports whatever is stored.
      with contextlib.suppress(Exception):
        if await self._is_stored(intervention):
          await self._announce_stored(
            intervention, planned, moved, answered, settled
          )
      raise
    await self._announce_stored(intervention, planned, moved, answered, settled)

  async def _is_stored(self, intervention: Intervention) -> bool:
    stored = await self.debates.list_interventions(
      self.debate_id, after_sequence=intervention.sequence - 1, limit=1
    )
    return bool(stored) and stored[0].id == intervention.id

  async def _announce_stored(
    self,
    intervention: Intervention,
    planned: Sequence[PlannedCorrection],
    moved: Sequence[str],
    answered: DirectedQuestion | None = None,
    settled: '_Settled | None' = None,
  ) -> None:
    # A batch reserves its sequences up to its last opening's.
    if (
      self.turn_sequence is None or self.turn_sequence <= intervention.sequence
    ):
      self.turn_sequence = None
    refs = None
    if self.challenges is not None:
      refs = [] if settled is None else settled.created
    await announce_intervention(self, intervention, refs)
    self.lives.pop(intervention.id, None)
    if self.fact_check is not None:
      await announce_corrections(
        self.fact_check.verifications,
        self.sink,
        intervention,
        planned,
        moved,
      )
    if answered is not None:
      await publish_question(self.sink, answered)
    if settled is not None:
      await self.announce_challenges(settled.resolved, 'resolved')
      await self.announce_challenges(settled.created, 'created')

  async def announce_challenges(
    self, challenges: Sequence[Challenge], event: str
  ) -> None:
    """Publish (`challenge.created` or `challenge.resolved`) and trace
    challenges already committed."""
    await publish_challenges(
      self.sink,
      'challenge.created' if event == 'created' else 'challenge.resolved',
      challenges,
    )
    for challenge in challenges:
      await self.record_trace(
        'challenge',
        round_number=challenge.resolved_round or challenge.round_number,
        intervention_id=challenge.resolved_by_intervention_id
        or challenge.source_intervention_id,
        agent_id=challenge.source_agent_id,
        payload=trace_payload(_trace_event(event, challenge), challenge),
      )

  async def expire_challenges(self, number: int) -> list[Challenge]:
    """Expire, in one short transaction, the pending challenges made
    `challenge_expiry_rounds` or more rounds before round `number`."""
    if self.challenges is None or number <= self.challenge_expiry_rounds:
      return []
    async with self.transactions.transaction():
      return await self.challenges.expire(
        self.debate_id,
        created_before_round=number - self.challenge_expiry_rounds + 1,
        round_number=number,
      )

  async def begin_round(self, number: int) -> None:
    self.round_ending = False
    self.end_round_requested = False
    await self.rounds.start_round(self.debate_id, number)
    self.open_round = number
    expired = await self.expire_challenges(number)
    await self.sink.publish(
      'round.started', self.debate_id, {'round_number': number}
    )
    await self.announce_challenges(expired, 'resolved')

  async def reopen_round(self, number: int) -> None:
    """Continue a round a pause or crash left open (or cancelled)."""
    self.round_ending = False
    await self.rounds.reopen_round(self.debate_id, number)
    self.open_round = number
    await self.sink.publish(
      'round.started',
      self.debate_id,
      {'round_number': number, 'resumed': True},
    )


# A debate has no round or turn limit (the moderator ends rounds with
# `end_round` and the debate with `stop`), so the super-step budget is
# effectively unbounded instead of derived from a configured size.
RECURSION_LIMIT = 1_000_000_000


def build_debate_graph(ctx: DebateContext) -> StateGraph[DebateGraphState]:
  """Return the uncompiled graph; callers compile it with a checkpointer."""
  config = ctx.debate.config

  async def initialize(state: DebateGraphState) -> dict[str, Any]:
    number = state.get('start_round', 1)
    reopen = state.get('resume_round', False)
    await ctx.set_status(DebateStatus.RUNNING)
    if reopen:
      await ctx.reopen_round(number)
    else:
      await ctx.begin_round(number)
    coordinator = CoordinatorState(
      participants=tuple(
        ParticipantRef(party_id=p.party.id, acronym=p.party.acronym)
        for p in ctx.participants
      ),
      round_number=1,
      challenge_tracking=ctx.challenges is not None,
      max_pair_exchanges=ctx.max_pair_exchanges,
    )
    if number > 1 or reopen:
      coordinator = await _replay(ctx, coordinator, number, include_open=reopen)
    return {'coordinator': coordinator.model_dump(mode='json')}

  async def select_speaker(state: DebateGraphState) -> dict[str, Any]:
    coordinator = _coordinator(state)
    # Outside the transcript lock; a pause or stop cancels it like any
    # other step, and a failure never stops the debate.
    await _update_memory(ctx, coordinator.round_number)
    async with ctx.transcript_lock:
      transcript = await ctx.debates.list_interventions(ctx.debate_id)
      update: dict[str, Any] = {
        'moderator_directive': await _directive(ctx, transcript, coordinator)
      }
      if ctx.challenges is not None:
        update['challenges'] = pending_for_coordinator(
          await ctx.challenges.pending(ctx.debate_id)
        )
        update['challenge_tracking'] = True
      coordinator = coordinator.model_copy(update=update)
      next_sequence = max(
        state['next_sequence'],
        max((i.sequence for i in transcript), default=0) + 1,
      )
      explanation = explain(coordinator)
      if ctx.end_round_requested:
        ctx.end_round_requested = False
        explanation = Explanation(
          EndRound(reason='moderator_ended'),
          None,
          (),
          explanation.eligible,
        )
      decision = explanation.decision
      ctx.turn_sequence = (
        next_sequence if isinstance(decision, SpeakerSelected) else None
      )
      # Decided under the lock: a question stored from now on cannot
      # count on this round's turns (see `question_feasible`).
      ctx.round_ending = isinstance(decision, EndRound)
    # Another party turn is due and the one just stored was not read yet:
    # pause before any tie-break call; an ended round or debate never
    # pauses here (the pause waits for the next round's first speaker).
    if (
      config.pause_after_each_intervention
      and ctx.auto_pause_due
      and isinstance(decision, SpeakerSelected)
    ):
      ctx.auto_pause_due = False
      ctx.turn_sequence = None
      raise AutoPause
    # The LLM, if asked, is asked outside the lock: the sequence is
    # already reserved and the decision stays a selected speaker.
    ambiguity: Ambiguity | None = None
    outcome: CoordinatorOutcome | None = None
    if ctx.hybrid is not None and may_be_ambiguous(coordinator, explanation):
      ambiguity, outcome = await _break_tie(
        ctx, ctx.hybrid, coordinator, explanation, transcript
      )
      decision = outcome.decision
      if outcome.llm_called:
        coordinator = coordinator.model_copy(
          update={'llm_calls': coordinator.llm_calls + 1}
        )
    record = _decision_record(explanation, decision, ambiguity, outcome)
    number = coordinator.round_number
    agent = decision.party_id if isinstance(decision, SpeakerSelected) else None
    with bind_log_context(round_id=number, agent_id=agent):
      logger.info(
        'Coordinator decision: %s',
        decision.reason,
        extra={'event': 'coordinator.decision', **record},
      )
    if isinstance(decision, SpeakerSelected):
      await ctx.record_trace(
        'speaker_selected',
        round_number=number,
        agent_id=decision.party_id,
        payload={
          'sequence': next_sequence,
          'pending_challenges': coordinator.challenge_counts(),
          **record,
        },
      )
    return {
      'coordinator': coordinator.model_dump(mode='json'),
      'decision': decision.model_dump(mode='json'),
      'next_sequence': next_sequence,
    }

  async def speak(state: DebateGraphState) -> dict[str, Any]:
    coordinator = _coordinator(state)
    decision = SpeakerSelected.model_validate(state['decision'])
    sequence = state['next_sequence']
    reused: _PreparedTurn | None = None
    if (
      decision.reason == 'opening'
      and config.parallel_openings
      and not ctx.opening_batch_attempted
    ):
      batch = await _parallel_openings(ctx, coordinator, decision, sequence)
      if isinstance(batch, dict):
        ctx.auto_pause_due = True
        return batch
      reused = batch
    if reused is not None:
      turn = reused
    else:
      pending: list[Challenge] = []
      addressed_by = None
      if ctx.challenges is not None:
        pending = await ctx.challenges.pending(ctx.debate_id)
        addressed_by = _challenge_counterpart(pending, decision)
      elif decision.reason == 'pending_reply':
        addressed_by = next(
          (
            p.requested_by
            for p in coordinator.pending_replies
            if p.party_id == decision.party_id
          ),
          None,
        )
      transcript = [
        i
        for i in await ctx.debates.list_interventions(ctx.debate_id)
        if i.sequence < sequence
      ]
      turn = await _prepare_turn(
        ctx,
        coordinator,
        decision,
        sequence=sequence,
        transcript=transcript,
        pending=pending,
        addressed_by=addressed_by,
      )
    streamed = await _stream_turn(ctx, turn, _gap_search(ctx, turn))
    if streamed.web_retry:
      turn, streamed = await _retry_with_web(ctx, turn, streamed.web_retry)
    updated, stored = await _persist_turn(ctx, coordinator, turn, streamed)
    updated = await _check_repetition(ctx, updated, turn, stored)
    ctx.auto_pause_due = True
    return {
      'coordinator': updated.model_dump(mode='json'),
      'decision': None,
      'next_sequence': sequence + 1,
    }

  async def end_round(state: DebateGraphState) -> dict[str, Any]:
    coordinator = _coordinator(state)
    decision = EndRound.model_validate(state['decision'])
    number = coordinator.round_number
    await ctx.rounds.complete_round(ctx.debate_id, number)
    ctx.open_round = None
    await ctx.sink.publish(
      'round.completed',
      ctx.debate_id,
      {
        'round_number': number,
        'status': 'completed',
        'reason': decision.reason,
      },
    )
    return {'decision': None}

  async def fact_check(state: DebateGraphState) -> dict[str, Any]:
    coordinator = _coordinator(state)
    number = coordinator.round_number
    if ctx.fact_check is not None:
      interventions = await ctx.debates.list_interventions(ctx.debate_id)
      await ctx.fact_check.run(
        debate=ctx.debate,
        participants=ctx.participants,
        round_number=number,
        interventions=interventions,
      )
    await ctx.begin_round(number + 1)
    return {
      'coordinator': start_round(coordinator, number + 1).model_dump(
        mode='json'
      ),
    }

  def after_select(state: DebateGraphState) -> Literal['speak', 'end_round']:
    decision = state['decision'] or {}
    return (
      'speak' if decision.get('kind') == 'speaker_selected' else 'end_round'
    )

  graph = StateGraph(DebateGraphState)
  graph.add_node('initialize', initialize)
  graph.add_node('select_speaker', select_speaker)
  graph.add_node('speak', speak)
  graph.add_node('end_round', end_round)
  graph.add_node('fact_check', fact_check)
  graph.add_edge(START, 'initialize')
  graph.add_edge('initialize', 'select_speaker')
  graph.add_conditional_edges(
    'select_speaker', after_select, ['speak', 'end_round']
  )
  graph.add_edge('speak', 'select_speaker')
  graph.add_edge('end_round', 'fact_check')
  graph.add_edge('fact_check', 'select_speaker')
  return graph


async def announce_intervention(
  ctx: DebateContext,
  intervention: Intervention,
  challenges: Sequence[Challenge] | None = None,
) -> None:
  """Publish `intervention.completed` and store the event's `seq`."""
  await publish_intervention(ctx.sink, ctx.debates, intervention, challenges)


async def publish_intervention(
  sink: EventSink,
  debates: DebateRepository,
  intervention: Intervention,
  challenges: Sequence[Challenge] | None = None,
) -> None:
  """Publish `intervention.completed` (party turns and moderator rows
  alike) and store the event's `seq`. With `challenges` (challenge
  tracking on), the payload also lists those the turn created."""
  payload: dict[str, Any] = {
    'intervention': intervention.model_dump(mode='json', exclude={'event_seq'})
  }
  if challenges is not None:
    payload['challenges'] = [challenge_ref(c) for c in challenges]
  event = await sink.publish(
    'intervention.completed',
    intervention.debate_id,
    payload,
    intervention_id=intervention.id,
  )
  await debates.set_intervention_event_seq(intervention.id, event.seq)


def _by_sequence(live: LiveIntervention) -> int:
  return live.sequence


@dataclass(frozen=True)
class _PreparedTurn:
  """A turn ready to stream: its live intervention (not yet announced),
  the request, and what its persistence needs from the prompt's view."""

  live: LiveIntervention
  speaker: Participant
  request: LLMRequest
  transcript: list[Intervention]
  pending: list[Challenge]
  answering: tuple[DirectedQuestion, Intervention] | None
  evidence: tuple[EvidencePassage, ...]
  correctable: int
  # `None` without web search; else the turn's external sources.
  external: tuple[ExternalPassage, ...] | None = None
  # Web search only: the turn's bounded query, and its messages rebuilt
  # with other external sources (the retry after a declared gap).
  web_query: str = ''
  messages_with: (
    Callable[[tuple[ExternalPassage, ...]], tuple[ChatMessage, ChatMessage]]
    | None
  ) = None


@dataclass(frozen=True)
class _StreamedTurn:
  """What a turn's stream produced (the published text)."""

  content: str
  truncated: bool
  requested: list[CorrectionMarker]
  # The stream was stopped early to regenerate the turn with these web
  # sources (the speaker declared a gap in its documents).
  web_retry: tuple[ExternalPassage, ...] = ()


async def _prepare_turn(
  ctx: DebateContext,
  coordinator: CoordinatorState,
  decision: SpeakerSelected,
  *,
  sequence: int,
  transcript: list[Intervention],
  pending: list[Challenge],
  addressed_by: str | None,
) -> _PreparedTurn:
  """Build the turn's prompt from `transcript` (the rows before it) and
  retrieve its evidence. Publishes nothing."""
  config = ctx.debate.config
  speaker = ctx.by_party[decision.party_id]
  is_opening = decision.reason == 'opening'
  live = LiveIntervention(
    intervention_id=uuid4().hex,
    party_id=speaker.party.id,
    acronym=speaker.party.acronym,
    display_name=speaker.spokesperson.display_name,
    round_number=coordinator.round_number,
    sequence=sequence,
    kind=InterventionKind.OPENING if is_opening else InterventionKind.REPLY,
    reason=decision.reason,
    addressed_by=addressed_by,
    note=decision.note,
  )
  # The question this turn answers is fixed here, with the prompt: a
  # question stored later is never resolved by this turn.
  answering = None
  directed: Intervention | DeriveDirected | None = DERIVE
  if ctx.questions is not None:
    answering = question_for_turn(
      await ctx.questions.pending(ctx.debate_id),
      transcript,
      speaker.party.id,
    )
    directed = None if answering is None else answering[1]
  memory = select_turn_memory(
    transcript,
    initial_topic=ctx.debate.topic,
    speaker_id=speaker.party.id,
    recent_limit=config.memory_recent_interventions,
    directed=directed,
  )
  recent = list(memory.recent)
  moderation = memory.moderator_context()
  digest: MemoryDigest | None = None
  if ctx.memory is not None and config.memory_summary_enabled:
    digest = await ctx.memory.digest(transcript, memory.recent)
  summary = None if digest is None else digest.text
  turn = TurnContext(
    round_number=coordinator.round_number,
    is_opening=is_opening,
    addressed_by=(None if addressed_by is None else ctx.by_party[addressed_by]),
    challenges=_challenge_notes(ctx, pending, speaker.party.id, transcript),
    repeated_sequence=await _repeated_sequence(
      ctx, transcript, speaker.party.id
    ),
    restated=_restated(ctx, transcript, speaker.party.id),
    discussed=(
      () if digest is not None else _discussed(ctx, transcript, memory.recent)
    ),
  )
  moderator_prompt = (
    answering[1].content
    if answering is not None
    else latest_moderator_prompt(transcript, speaker.party.id)
  )
  feedback = await ctx.feedback_candidates(coordinator.round_number)
  evidence = await retrieve_evidence(
    ctx.retrieval,
    build_retrieval_query(
      memory.topic, memory.query_context, moderator=moderator_prompt
    ),
    debate_id=ctx.debate_id,
    round_number=coordinator.round_number,
    agent_id=speaker.party.id,
    logs=ctx.retrieval_logs,
    documents=ctx.documents,
    party_id=speaker.party.id,
    cache=ctx.retrieval_cache,
    trace=ctx.trace,
  )
  web_query = build_web_query(
    memory.topic,
    None if answering is None else answering[1].content,
    latest_moderator_prompt(transcript, speaker.party.id),
  )
  external = await search_external(
    ctx.search,
    evidence,
    web_query,
    debate_id=ctx.debate_id,
    agent_id=speaker.party.id,
    round_number=coordinator.round_number,
    intervention_id=live.intervention_id,
  )

  def messages_with(
    sources: tuple[ExternalPassage, ...],
  ) -> tuple[ChatMessage, ChatMessage]:
    return build_documentary_messages(
      question=memory.topic,
      speaker=speaker,
      participants=ctx.participants,
      recent=recent,
      turn=turn,
      max_words=config.max_words_per_intervention,
      evidence=evidence,
      feedback=feedback,
      moderation=moderation,
      summary=summary,
      external=sources,
    )

  messages = messages_with(external or ())
  if digest is not None or ctx.memory is not None:
    _log_context_built(
      ctx,
      round_number=coordinator.round_number,
      agent_id=speaker.party.id,
      recent=len(recent),
      digest=digest,
      context_chars=sum(len(m.content) for m in messages),
    )
  # Own contradicted claims whose resolution can still move forward
  # (`open`, or `acknowledged` → `corrected`; `corrected` is final):
  # only then can a metadata block matter, so only then is it read past
  # the word limit and given room in `max_tokens`.
  correctable = sum(
    1
    for c in feedback
    if c.contradicted
    and c.claim.speaker_id == speaker.party.id
    and c.resolution is not ClaimResolution.CORRECTED
  )
  profile = ctx.model_profile
  request = LLMRequest(
    messages=messages,
    model=ctx.default_model,
    max_tokens=intervention_max_tokens(
      profile,
      config.max_words_per_intervention,
      ctx.words_to_tokens * ctx.max_tokens_headroom,
    )
    + metadata_token_allowance(correctable),
    temperature=profile.temperature,
    reasoning_effort=profile.reasoning_effort,
    metadata={
      'debate_id': ctx.debate_id,
      'agent_id': speaker.party.id,
      'agent_acronym': speaker.party.acronym,
      'purpose': 'intervention',
      'round_number': str(coordinator.round_number),
      'intervention_id': live.intervention_id,
      'max_words': str(config.max_words_per_intervention),
    },
  )
  return _PreparedTurn(
    live=live,
    speaker=speaker,
    request=request,
    transcript=transcript,
    pending=pending,
    answering=answering,
    evidence=evidence,
    correctable=correctable,
    external=external,
    web_query=web_query,
    messages_with=None if external is None else messages_with,
  )


async def _stream_turn(
  ctx: DebateContext,
  turn: _PreparedTurn,
  on_gap: Callable[[], Awaitable[tuple[ExternalPassage, ...]]] | None = None,
) -> _StreamedTurn:
  """Announce the turn and stream it under the word limit; every event
  carries the turn's own intervention id.

  `on_gap` (web search debates) is awaited once, with the stream paused,
  as soon as the streamed text declares missing local evidence: when it
  returns sources the stream stops there (`web_retry`); otherwise the
  same stream is read on to its end."""
  config = ctx.debate.config
  live = turn.live
  await ctx.sink.publish(
    'intervention.started',
    ctx.debate_id,
    live.started_payload(),
    intervention_id=live.intervention_id,
  )
  ctx.lives[live.intervention_id] = live
  limiter = CorrectionStream(
    config.max_words_per_intervention,
    collect_after_limit=turn.correctable > 0,
  )

  async def emit(text: str) -> None:
    if text:
      await ctx.sink.publish(
        'intervention.token',
        ctx.debate_id,
        {'text': text},
        intervention_id=live.intervention_id,
      )
      live.text += text

  events = ctx.llm.stream(turn.request)
  read_to_end = True
  # Why the stream is closed early, for the call's cost record.
  end_reason: CallEndReason | None = None
  try:
    async for event in events:
      if isinstance(event, StreamCompleted):
        # A provider cut (not our word limit): evidence for tuning the
        # model profile's token headroom; nothing else changes.
        if event.response.finish_reason == 'length':
          logger.warning(
            'Debate %s round %d: turn of %s cut by the provider at'
            ' max_tokens=%s',
            ctx.debate_id,
            live.round_number,
            live.party_id,
            turn.request.max_tokens,
          )
        continue
      await emit(limiter.feed(event.text))
      if limiter.done:
        read_to_end = False
        end_reason = 'cancelled_word_limit'
        break
      if on_gap is not None and declares_missing_evidence(live.text):
        gap, on_gap = on_gap, None
        found = await gap()
        if found:
          end_reason = 'cancelled_web_search_retry'
          return _StreamedTurn(
            content=live.text, truncated=False, requested=[], web_retry=found
          )
  finally:
    with call_end_reason(end_reason):
      await _close(events)
  if not limiter.truncated:
    await emit(limiter.finish())
  return _StreamedTurn(
    content=limiter.text,
    truncated=limiter.truncated,
    requested=_requested_corrections(
      limiter, read_to_end, ctx.debate_id, live.intervention_id
    ),
  )


def _gap_search(
  ctx: DebateContext, turn: _PreparedTurn
) -> Callable[[], Awaitable[tuple[ExternalPassage, ...]]] | None:
  """The search a web search debate turn runs when its speaker declares
  its documents do not cover the question; `None` when the turn has no
  web search or already searched."""
  if turn.messages_with is None or turn.external:
    return None
  live = turn.live

  async def search() -> tuple[ExternalPassage, ...]:
    return (
      await search_external(
        ctx.search,
        turn.evidence,
        turn.web_query,
        debate_id=ctx.debate_id,
        agent_id=live.party_id,
        round_number=live.round_number,
        intervention_id=live.intervention_id,
        force=True,
      )
      or ()
    )

  return search


async def _retry_with_web(
  ctx: DebateContext,
  turn: _PreparedTurn,
  external: tuple[ExternalPassage, ...],
) -> tuple[_PreparedTurn, _StreamedTurn]:
  """Discard the stopped first text (`intervention.cancelled`,
  `web_search_retry`) and stream the same intervention anew with the
  web sources found for its declared gap."""
  live = turn.live
  assert turn.messages_with is not None
  logger.info(
    'Debate %s: %s declared missing evidence; retrying %s with %d web sources',
    ctx.debate_id,
    live.party_id,
    live.intervention_id,
    len(external),
    extra={
      'event': 'search.retry',
      'debate_id': ctx.debate_id,
      'agent_id': live.party_id,
      'intervention_id': live.intervention_id,
    },
  )
  ctx.lives.pop(live.intervention_id, None)
  await ctx.sink.publish(
    'intervention.cancelled',
    ctx.debate_id,
    {'reason': WEB_SEARCH_RETRY_REASON},
    intervention_id=live.intervention_id,
  )
  live.text = ''
  retried = replace(
    turn,
    request=turn.request.model_copy(
      update={'messages': turn.messages_with(external)}
    ),
    external=external,
  )
  return retried, await _stream_turn(ctx, retried)


async def _persist_turn(
  ctx: DebateContext,
  coordinator: CoordinatorState,
  turn: _PreparedTurn,
  streamed: _StreamedTurn,
) -> tuple[CoordinatorState, '_StoredTurn']:
  """Process the turn's mentions, validate its citations, persist it
  (with its corrections, answered question and challenges) and return
  the coordinator after it, with what was stored."""
  live = turn.live
  speaker_id = turn.speaker.party.id
  content = streamed.content
  scan = classify_mentions(content, coordinator.participants, speaker_id)
  addressed_to = scan.addressed
  for invalid in scan.invalid:
    logger.info(
      'Debate %s: intervention %s ignored mention @%s (%s)',
      ctx.debate_id,
      live.intervention_id,
      invalid.acronym,
      invalid.reason,
    )
    await ctx.record_trace(
      'challenge',
      round_number=coordinator.round_number,
      intervention_id=live.intervention_id,
      agent_id=speaker_id,
      payload={
        'event': 'invalid_target',
        'acronym': invalid.acronym,
        'reason': invalid.reason,
      },
    )
  outcome = validate_citations(content, turn.evidence, turn.external)
  intervention = Intervention(
    id=live.intervention_id,
    debate_id=ctx.debate_id,
    round_number=coordinator.round_number,
    sequence=live.sequence,
    speaker_id=speaker_id,
    kind=live.kind,
    content=content,
    addressed_to=addressed_to,
    truncated=streamed.truncated,
    citations=outcome.citations,
    external_citations=outcome.external_citations,
    evidence_status=outcome.evidence_status,
    invalid_citation_markers=outcome.invalid_markers,
  )
  plan = None
  if ctx.challenges is not None:
    plan = plan_challenges(
      scan,
      intervention=intervention,
      transcript=turn.transcript,
      pending=turn.pending,
    )
  await ctx.persist_intervention(
    intervention,
    streamed.requested,
    answers=None if turn.answering is None else turn.answering[0].id,
    challenges=plan,
  )
  updated = record_turn(
    coordinator,
    speaker_id,
    addressed_to,
    exchange_with=None if plan is None else plan.resolution.exchange_with,
    used_reply_request=plan is not None and plan.resolution.used_reply_request,
  )
  return updated, _StoredTurn(intervention, plan)


@dataclass(frozen=True)
class _StoredTurn:
  intervention: Intervention
  plan: ChallengePlan | None


async def _check_repetition(
  ctx: DebateContext,
  coordinator: CoordinatorState,
  turn: _PreparedTurn,
  stored: _StoredTurn,
) -> CoordinatorState:
  """Check the persisted turn for repetition (no LLM call; see
  `orchestration.repetition`), store its flags and drop the repeated
  challenges in one short transaction under `write_lock`, then announce
  them. The published text is never touched. A failure only loses the
  flags: the debate goes on."""
  detection = ctx.repetition
  if detection is None:
    return coordinator
  intervention = stored.intervention
  speaker = intervention.speaker_id
  try:
    flags, dropped = await _detect_and_store(ctx, detection, turn, stored)
  except Exception:  # a cancellation is never caught
    logger.exception(
      'Debate %s: repetition check of %s failed',
      ctx.debate_id,
      intervention.id,
      extra={'event': 'repetition.check_failed'},
    )
    return coordinator
  for flag in flags:
    await _announce_flag(ctx, intervention, flag)
  await ctx.announce_challenges(dropped, 'resolved')
  return apply_repetition(
    coordinator,
    speaker,
    flagged=bool(flags),
    circular_with=[
      f.counterpart_id
      for f in flags
      if f.kind == 'circular_exchange' and f.counterpart_id is not None
    ],
  )


async def _detect_and_store(
  ctx: DebateContext,
  detection: RepetitionDetection,
  turn: _PreparedTurn,
  stored: _StoredTurn,
) -> tuple[list[RepetitionFlag], list[Challenge]]:
  intervention, plan = stored.intervention, stored.plan
  history: list[Challenge] = []
  if ctx.challenges is not None:
    history = await ctx.challenges.list_for_debate(ctx.debate_id)
  answered = set() if plan is None else set(plan.resolution.ids)
  exchange = None if plan is None else plan.resolution.exchange_with
  facts = TurnFacts(
    intervention=intervention,
    transcript=turn.transcript,
    answered_kinds=frozenset(c.kind for c in turn.pending if c.id in answered),
    counterparts=tuple(
      dict.fromkeys(
        [*intervention.addressed_to, *([exchange] if exchange else [])]
      )
    ),
    created=[c for c in history if c.source_intervention_id == intervention.id],
    history=history,
  )
  check = await check_repetition(facts, detection.config, detection.cache)
  if check.exemption is not None:
    logger.info(
      'Repetition check of %s: exempted (%s)',
      intervention.id,
      check.exemption,
      extra={
        'event': 'repetition.exempted',
        'debate_id': ctx.debate_id,
        'intervention_id': intervention.id,
        'exemption': check.exemption,
      },
    )
  for found in check.restated:
    detection.restated[intervention.id] = found
    logger.info(
      'Repetition check of %s: restates intervention %s of %s',
      intervention.id,
      found.compared_intervention_id,
      found.counterpart_id,
      extra={
        'event': 'repetition.restated',
        'debate_id': ctx.debate_id,
        'intervention_id': intervention.id,
        'counterpart_id': found.counterpart_id,
        'compared_intervention_id': found.compared_intervention_id,
      },
    )
  if not check.flags:
    return [], []
  drop = [
    f.challenge_id
    for f in check.flags
    if f.kind == 'repeated_challenge' and f.challenge_id is not None
  ]
  async with ctx.write_lock, ctx.transactions.transaction():
    flags = [await detection.flags.add(f) for f in check.flags]
    dropped: list[Challenge] = []
    if drop and ctx.challenges is not None:
      dropped = await ctx.challenges.drop(
        drop,
        debate_id=ctx.debate_id,
        reason=REPEATED_ANSWERED_REASON,
        round_number=intervention.round_number,
      )
  return flags, dropped


async def _announce_flag(
  ctx: DebateContext, intervention: Intervention, flag: RepetitionFlag
) -> None:
  with bind_log_context(
    round_id=intervention.round_number, agent_id=flag.speaker_id
  ):
    logger.info(
      'Repetition detected: %s',
      flag.reason,
      extra={
        'event': 'repetition.detected',
        'debate_id': ctx.debate_id,
        'intervention_id': intervention.id,
        'kind': flag.kind,
        'reason': flag.reason,
      },
    )
  await ctx.sink.publish(
    'intervention.flagged',
    ctx.debate_id,
    flag_payload(flag),
    intervention_id=intervention.id,
  )
  await ctx.record_trace(
    'repetition',
    round_number=intervention.round_number,
    intervention_id=intervention.id,
    agent_id=flag.speaker_id,
    payload={
      'kind': flag.kind,
      'compared_intervention_id': flag.compared_intervention_id,
      'counterpart_id': flag.counterpart_id,
      'challenge_id': flag.challenge_id,
      'after_topic_change': flag.after_topic_change,
      'ngram_score': flag.ngram_score,
      'embedding_score': flag.embedding_score,
      'reason': flag.reason,
    },
  )


async def _parallel_openings(
  ctx: DebateContext,
  coordinator: CoordinatorState,
  decision: SpeakerSelected,
  sequence: int,
) -> dict[str, Any] | _PreparedTurn | None:
  """Run the round-1 openings still owed as one batch (see
  `orchestration.parallel_openings`) and return the graph update; or,
  when the batch does not apply or the budget refuses it, the turn to
  stream sequentially (the selected speaker's, already prepared, or
  `None`)."""
  ctx.opening_batch_attempted = True
  parties = opening_batch(coordinator)
  if len(parties) < 2 or parties[0] != decision.party_id:
    log_batch(
      'openings.batch_fallback',
      debate_id=ctx.debate_id,
      party_ids=parties,
      reason='single_opener' if len(parties) < 2 else 'order',
    )
    return None
  pending: list[Challenge] = []
  if ctx.challenges is not None:
    pending = await ctx.challenges.pending(ctx.debate_id)
  # One snapshot for every opener: the rows before the batch.
  transcript = [
    i
    for i in await ctx.debates.list_interventions(ctx.debate_id)
    if i.sequence < sequence
  ]
  turns: list[_PreparedTurn] = []
  for offset, party_id in enumerate(parties):
    turns.append(
      await _prepare_turn(
        ctx,
        coordinator,
        SpeakerSelected(party_id=party_id, reason='opening'),
        sequence=sequence + offset,
        transcript=transcript,
        pending=pending,
        addressed_by=None,
      )
    )
  try:
    holds = BatchHolds.reserve(
      ctx.llm, {t.live.intervention_id: t.request for t in turns}
    )
  except BudgetExceededError as refused:
    log_batch(
      'openings.batch_fallback',
      debate_id=ctx.debate_id,
      party_ids=parties,
      reason=refused.reason,
      estimate_eur=None
      if refused.estimate_eur is None
      else str(refused.estimate_eur),
      remaining_eur=str(refused.remaining_eur),
    )
    await ctx.record_trace(
      'openings_batch',
      round_number=coordinator.round_number,
      payload={
        'event': 'fallback',
        'reason': refused.reason,
        'party_ids': list(parties),
      },
    )
    return turns[0]
  return await _run_batch(ctx, coordinator, turns, holds, sequence)


async def _run_batch(
  ctx: DebateContext,
  coordinator: CoordinatorState,
  turns: Sequence[_PreparedTurn],
  holds: BatchHolds,
  sequence: int,
) -> dict[str, Any]:
  parties = [t.speaker.party.id for t in turns]
  last = sequence + len(turns) - 1
  # Moderator rows written meanwhile go after the whole batch.
  ctx.turn_sequence = last
  limit = max(1, ctx.max_parallel_llm_calls)
  started = time.monotonic()
  log_batch(
    'openings.batch_started',
    debate_id=ctx.debate_id,
    party_ids=parties,
    reserved_eur=str(holds.reserved),
    concurrency=limit,
  )
  await ctx.record_trace(
    'openings_batch',
    round_number=coordinator.round_number,
    payload={
      'event': 'started',
      'party_ids': parties,
      'reserved_eur': str(holds.reserved),
      'concurrency': limit,
    },
  )
  semaphore = asyncio.Semaphore(limit)

  async def generate(turn: _PreparedTurn) -> _StreamedTurn | Exception:
    async with semaphore:
      claimed = dataclasses.replace(
        turn, request=holds.claim(turn.live.intervention_id, turn.request)
      )
      try:
        return await _stream_turn(ctx, claimed)
      except Exception as error:  # a cancellation is never caught
        return error

  tasks = [asyncio.create_task(generate(t)) for t in turns]
  persisted: list[str] = []
  failed: list[str] = []
  try:
    for turn, task in zip(turns, tasks, strict=True):
      # Strictly in the configured order: a turn done early waits.
      # Shielded: a cancellation reaches this loop first, so the
      # `finally` cancels every call at once (cancelling only this one
      # would free its slot to a call that has not started yet).
      result = await asyncio.shield(task)
      if isinstance(result, Exception):
        failed.append(turn.speaker.party.id)
        await _opening_failed(ctx, turn, result)
        continue
      async with ctx.write_lock:
        coordinator, stored = await _persist_turn(
          ctx, coordinator, turn, result
        )
      persisted.append(turn.speaker.party.id)
      coordinator = await _check_repetition(ctx, coordinator, turn, stored)
  finally:
    for task in tasks:
      task.cancel()
    # Every call settles its ledger row before the holds are given back.
    await asyncio.gather(*tasks, return_exceptions=True)
    released = holds.release()
    if released:
      logger.info(
        'Parallel openings: released %s EUR of unclaimed holds',
        released,
        extra={'event': 'openings.batch_released', 'debate_id': ctx.debate_id},
      )
  if ctx.turn_sequence == last:
    ctx.turn_sequence = None
  log_batch(
    'openings.batch_completed',
    debate_id=ctx.debate_id,
    party_ids=parties,
    started=started,
    persisted=persisted,
    failed=failed,
    reserved_eur=str(holds.reserved),
    concurrency=limit,
  )
  await ctx.record_trace(
    'openings_batch',
    round_number=coordinator.round_number,
    payload={'event': 'completed', 'persisted': persisted, 'failed': failed},
  )
  return {
    'coordinator': coordinator.model_dump(mode='json'),
    'decision': None,
    'next_sequence': last + 1,
  }


async def _opening_failed(
  ctx: DebateContext, turn: _PreparedTurn, error: Exception
) -> None:
  """Close an opener whose call failed: never persisted, it opens later
  through the sequential opening rule."""
  live = turn.live
  logger.warning(
    'Debate %s: parallel opening of %s failed: %s',
    ctx.debate_id,
    live.party_id,
    type(error).__name__,
    extra={'event': 'openings.opening_failed'},
  )
  if ctx.lives.pop(live.intervention_id, None) is not None:
    await ctx.sink.publish(
      'intervention.cancelled',
      ctx.debate_id,
      {'reason': OPENING_FAILED_REASON},
      intervention_id=live.intervention_id,
    )
  await ctx.record_trace(
    'execution_failed',
    round_number=live.round_number,
    intervention_id=live.intervention_id,
    agent_id=live.party_id,
    payload={
      'stage': 'parallel_opening',
      'error_type': type(error).__name__,
    },
  )


def _requested_corrections(
  stream: CorrectionStream,
  read_to_end: bool,
  debate_id: str,
  intervention_id: str,
) -> list[CorrectionMarker]:
  """The corrections the turn's metadata block declares; none when the
  stream was abandoned before its end (a partial block is never trusted).
  Legacy inline markers were only removed from the text: logged."""
  if stream.legacy_markers:
    logger.info(
      'Debate %s: intervention %s legacy correction markers ignored: %s',
      debate_id,
      intervention_id,
      ', '.join(m.ref for m in stream.legacy_markers),
    )
  if not read_to_end:
    if stream.metadata is not None:
      logger.info(
        'Debate %s: intervention %s metadata block ignored: stream abandoned',
        debate_id,
        intervention_id,
      )
    return []
  return parse_metadata(stream.metadata)


async def _close(events: AsyncIterator[StreamEvent]) -> None:
  """Close a stream early so the provider stops and the cost is settled."""
  aclose = getattr(events, 'aclose', None)
  if aclose is not None:
    await aclose()


async def _replay(
  ctx: DebateContext,
  coordinator: CoordinatorState,
  number: int,
  *,
  include_open: bool = False,
) -> CoordinatorState:
  """The coordinator positioned at the start of round `number`, with the
  debate-wide history (last speaker, turn order) of the persisted
  interventions of the earlier rounds.

  With `include_open` (a resumed round), it is positioned after the
  persisted interventions of round `number` too, so per-round and
  per-party counts, pending replies and the last speaker carry on. A
  cancelled intervention was never persisted, so it does not count.
  The anti-loop count and the reply requests used come from the
  challenges each turn resolved (see `resolution_of`); repetition marks
  and circular pairs from the stored repetition flags."""
  stored: list[Challenge] = []
  if ctx.challenges is not None:
    stored = await ctx.challenges.list_for_debate(ctx.debate_id)
  flags: dict[str, list[RepetitionFlag]] = {}
  if ctx.repetition is not None:
    for flag in await ctx.repetition.flags.list_for_debate(ctx.debate_id):
      flags.setdefault(flag.intervention_id, []).append(flag)
  for intervention in await ctx.debates.list_interventions(ctx.debate_id):
    # Moderator rows are never turns: they count against no cap.
    if (
      not intervention.is_party_turn
      or intervention.speaker_id not in coordinator.party_ids
    ):
      continue
    if intervention.round_number > number or (
      intervention.round_number == number and not include_open
    ):
      break
    if intervention.round_number != coordinator.round_number:
      coordinator = start_round(coordinator, intervention.round_number)
    resolved = resolution_of(stored, intervention.id)
    coordinator = record_turn(
      coordinator,
      intervention.speaker_id,
      intervention.addressed_to,
      exchange_with=resolved.exchange_with,
      used_reply_request=resolved.used_reply_request,
    )
    if ctx.repetition is not None:
      own = flags.get(intervention.id, [])
      coordinator = apply_repetition(
        coordinator,
        intervention.speaker_id,
        flagged=bool(own),
        circular_with=[
          f.counterpart_id
          for f in own
          if f.kind == 'circular_exchange' and f.counterpart_id is not None
        ],
      )
  if include_open and coordinator.round_number == number:
    return coordinator
  return start_round(coordinator, number)


async def _directive(
  ctx: DebateContext,
  transcript: Sequence[Intervention],
  coordinator: CoordinatorState,
) -> str | None:
  """The party the moderator directs next: the target of the latest
  pending directed question still below its cap in the round (from the
  transcript without questions)."""
  if ctx.questions is None:
    row = pending_directive(transcript, coordinator.party_ids)
    return None if row is None else row.addressed_to[0]
  question = directive_question(
    await ctx.questions.pending(ctx.debate_id), coordinator.eligible()
  )
  return None if question is None else question.target_party


def _trace_event(event: str, challenge: Challenge) -> str:
  """`created`, `resolved` (answered), `expired` or `dropped`."""
  if event == 'created' or challenge.status is ChallengeStatus.ANSWERED:
    return event
  return challenge.status.value


@dataclass(frozen=True)
class _Settled:
  """Challenges a turn's transaction created and resolved."""

  created: list[Challenge] = field(default_factory=list)
  resolved: list[Challenge] = field(default_factory=list)


async def _write_challenges(
  repo: ChallengeRepository, intervention: Intervention, plan: ChallengePlan
) -> _Settled:
  """Inside the turn's transaction: resolve first (a new challenge is
  never resolved by the turn that made it), then create."""
  resolved = await repo.resolve(
    plan.resolution.ids,
    intervention.id,
    debate_id=intervention.debate_id,
    round_number=intervention.round_number,
  )
  created = [await repo.insert(c) for c in plan.created]
  return _Settled(created=created, resolved=resolved)


async def _break_tie(
  ctx: DebateContext,
  hybrid: HybridCoordination,
  coordinator: CoordinatorState,
  explanation: Explanation,
  transcript: Sequence[Intervention],
) -> tuple[Ambiguity | None, CoordinatorOutcome]:
  """Gather the value signals of a balance tie and, when it is a real
  ambiguity, let the hybrid coordinator resolve it."""
  number = coordinator.round_number
  stored: list[Challenge] = []
  if ctx.challenges is not None:
    stored = await ctx.challenges.list_for_debate(ctx.debate_id)
  answered = [
    c
    for c in stored
    if c.status is ChallengeStatus.ANSWERED and c.resolved_round == number
  ]
  contradicted = [
    v
    for v in await ctx.feedback_candidates(number)
    if v.verdict is not None
    and v.verdict.status is VerificationStatus.CONTRADICTED
    and v.resolution is ClaimResolution.OPEN
  ]
  context = SignalContext(
    answered_challenges=len(answered),
    open_contradictions=len(contradicted),
    topic_changed=_topic_changed_since_last_turn(transcript),
  )
  ambiguity = detect_ambiguity(coordinator, explanation, context)
  decision = explanation.decision
  assert isinstance(decision, SpeakerSelected)
  if ambiguity is None:
    return None, CoordinatorOutcome(decision)
  pending = [c for c in stored if c.status is ChallengeStatus.PENDING]
  brief = build_brief(
    topic=current_topic(ctx.debate.topic, transcript),
    transcript=transcript,
    participants={p.party.id: p.party.acronym for p in ctx.participants},
    candidates=ambiguity.candidates,
    challenges=[*pending, *answered],
  )
  outcome = await resolve_ambiguity(
    ctx.llm,
    ambiguity,
    brief,
    config=hybrid,
    debate_id=ctx.debate_id,
    round_number=number,
    calls_this_round=coordinator.llm_calls,
  )
  return ambiguity, outcome


async def _update_memory(ctx: DebateContext, round_number: int) -> None:
  """Let the memory keeper summarize the turns that left the recent
  window, when due, and trace the stored attempt."""
  config = ctx.debate.config
  if ctx.memory is None or not config.memory_summary_enabled:
    return
  transcript = await ctx.debates.list_interventions(ctx.debate_id)
  outcome = await ctx.memory.update(
    transcript,
    recent_limit=config.memory_recent_interventions,
    round_number=round_number,
  )
  if outcome is not None:
    await ctx.record_trace(
      'memory_updated',
      round_number=round_number,
      intervention_id=outcome.record.covers_through_intervention_id,
      agent_id='summarizer',
      payload=outcome.trace(),
    )


def _log_context_built(
  ctx: DebateContext,
  *,
  round_number: int,
  agent_id: str,
  recent: int,
  digest: MemoryDigest | None,
  context_chars: int,
) -> None:
  with bind_log_context(round_id=round_number, agent_id=agent_id):
    logger.info(
      'Memory context built',
      extra={
        'event': 'memory.context_built',
        'debate_id': ctx.debate_id,
        'recent_count': recent,
        'summary_version': None if digest is None else digest.summary_version,
        'summary_chars': 0 if digest is None else digest.summary_chars,
        'excerpts': 0 if digest is None else digest.excerpts,
        'truncations': 0 if digest is None else digest.truncations,
        'context_chars': context_chars,
      },
    )


def _topic_changed_since_last_turn(transcript: Sequence[Intervention]) -> bool:
  for intervention in reversed(transcript):
    if intervention.is_party_turn:
      return False
    if intervention.kind is InterventionKind.TOPIC_CHANGE:
      return True
  return False


def _decision_record(
  explanation: Explanation,
  decision: SpeakerSelected | EndRound,
  ambiguity: Ambiguity | None,
  outcome: CoordinatorOutcome | None,
) -> dict[str, Any]:
  """How a coordinator decision was reached (trace payload and log
  fields; never transcript text)."""
  record: dict[str, Any] = {
    'reason': decision.reason,
    'rule': explanation.rule,
    'deferred': list(explanation.deferred),
    'eligible': list(explanation.eligible),
    'ambiguity': None
    if ambiguity is None
    else {
      'candidates': list(ambiguity.candidates),
      'signals': list(ambiguity.signals),
      'fallback': ambiguity.fallback.party_id,
    },
    'llm_called': False,
    'llm_used': False,
    'llm_call_id': None,
    'llm_rejected': None,
    'fallback_reason': None,
    'note': decision.note if isinstance(decision, SpeakerSelected) else None,
  }
  if outcome is not None:
    record.update(outcome.trace())
  return record


def _challenge_counterpart(
  pending: Sequence[Challenge], decision: SpeakerSelected
) -> str | None:
  """Whom the selected turn replies to: the source of the oldest
  challenge it owes (`pending_reply`), or the target of its oldest reply
  request (`reply_request`)."""
  speaker = decision.party_id
  if decision.reason == 'pending_reply':
    owed = (
      c.source_agent_id
      for c in pending
      if not c.is_reply_request and c.target_agent_id == speaker
    )
    return next(owed, None)
  if decision.reason == 'reply_request':
    requests = (
      c.target_agent_id
      for c in pending
      if c.is_reply_request and c.source_agent_id == speaker
    )
    return next(requests, None)
  return None


async def _repeated_sequence(
  ctx: DebateContext, transcript: Sequence[Intervention], speaker_id: str
) -> int | None:
  """The sequence of the speaker's last turn when it was flagged for
  repetition (its prompt then asks for something new)."""
  if ctx.repetition is None:
    return None
  last = next(
    (
      i
      for i in reversed(transcript)
      if i.is_party_turn and i.speaker_id == speaker_id
    ),
    None,
  )
  if last is None:
    return None
  flags = await ctx.repetition.flags.for_intervention(ctx.debate_id, last.id)
  return last.sequence if flags else None


def _challenge_notes(
  ctx: DebateContext,
  pending: Sequence[Challenge],
  speaker_id: str,
  transcript: Sequence[Intervention],
) -> tuple[ChallengeNote, ...]:
  """The pending challenges addressed to the speaker, for its prompt,
  each with the sentence of its turn that addressed the speaker."""
  rows = {i.id: i for i in transcript}
  acronym = ctx.by_party[speaker_id].party.acronym
  notes: list[ChallengeNote] = []
  for c in pending:
    if (
      c.is_reply_request
      or c.target_agent_id != speaker_id
      or c.source_agent_id not in ctx.by_party
    ):
      continue
    source = rows.get(c.source_intervention_id)
    notes.append(
      ChallengeNote(
        source=ctx.by_party[c.source_agent_id],
        kind=c.kind,
        sequence=None if source is None else source.sequence,
        excerpt=(
          None if source is None else challenge_excerpt(source.content, acronym)
        ),
      )
    )
  return tuple(notes)


def _restated(
  ctx: DebateContext, transcript: Sequence[Intervention], speaker_id: str
) -> tuple[int, str, int] | None:
  """`(own sequence, other acronym, other sequence)` when the speaker's
  last turn restated another party's turn this run (see
  `orchestration.repetition`), else `None`."""
  if ctx.repetition is None:
    return None
  last = next(
    (
      i
      for i in reversed(transcript)
      if i.is_party_turn and i.speaker_id == speaker_id
    ),
    None,
  )
  found = None if last is None else ctx.repetition.restated.get(last.id)
  if last is None or found is None or found.counterpart_id not in ctx.by_party:
    return None
  other = ctx.by_party[found.counterpart_id].party.acronym
  return (last.sequence, other, found.compared_sequence)


def _discussed(
  ctx: DebateContext,
  transcript: Sequence[Intervention],
  recent: Sequence[Intervention],
) -> tuple[str, ...]:
  """One short line per party turn of the current topic older than the
  turns the prompt shows in full (the latest `DISCUSSED_LIMIT`); used
  only without a memory summary, which already covers them."""
  changes = [i for i in transcript if i.kind is InterventionKind.TOPIC_CHANGE]
  floor = changes[-1].sequence if changes else 0
  shown = {i.id for i in recent}
  oldest = min((i.sequence for i in recent), default=None)
  older = [
    i
    for i in transcript
    if i.is_party_turn
    and i.sequence > floor
    and i.id not in shown
    and (oldest is None or i.sequence < oldest)
    and i.speaker_id in ctx.by_party
  ][-DISCUSSED_LIMIT:]
  return tuple(
    discussed_line(i, ctx.by_party[i.speaker_id].party.acronym) for i in older
  )


def _coordinator(state: DebateGraphState) -> CoordinatorState:
  if state['coordinator'] is None:
    raise RuntimeError('the debate graph was not initialized')
  return CoordinatorState.model_validate(state['coordinator'])
