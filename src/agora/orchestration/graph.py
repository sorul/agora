"""Dynamic debate graph.

`initialize → select_speaker → (speak → select_speaker)* → end_round →
fact_check → (select_speaker … | finish)`. The deterministic coordinator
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

In documentary mode the speak node first retrieves evidence for the turn
(see `orchestration.grounding`), renders it into the documentary prompt
and, after streaming, validates the cited `[Fn]` markers before the
intervention is persisted; retrieval failures mean "no evidence", never
a failed debate.

The `fact_check` node verifies every finished round, the last one
included, before the next round starts or the debate finishes (see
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
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from agora.billing.budget import BudgetGuard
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
from agora.knowledge.ports import RetrievalLogRepository
from agora.llm.catalog import (
  FAKE_PROFILE,
  ModelProfile,
  intervention_max_tokens,
)
from agora.llm.ports import (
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
  RetrievalProvider,
  build_retrieval_query,
  retrieve_evidence,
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
from agora.orchestration.prompts import (
  ChallengeNote,
  TurnContext,
  build_documentary_messages,
  build_intervention_messages,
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
  live: LiveIntervention | None = None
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
  # Diagnostic trace (fail-safe, its own connection); `None` records none.
  trace: TraceRecorder | None = None
  by_party: dict[str, Participant] = field(init=False)

  def __post_init__(self) -> None:
    self.by_party = {p.party.id: p for p in self.participants}

  @property
  def debate_id(self) -> str:
    return self.debate.id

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
    self.turn_sequence = None
    refs = None
    if self.challenges is not None:
      refs = [] if settled is None else settled.created
    await announce_intervention(self, intervention, refs)
    self.live = None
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


def recursion_limit(rounds: int, max_interventions_per_round: int) -> int:
  """Super-step budget: two steps per turn plus round (select, end,
  fact check) and debate overhead."""
  return rounds * (max_interventions_per_round * 2 + 5) + 10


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
      max_interventions_per_round=config.max_interventions_per_round,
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
      decision = explanation.decision
      ctx.turn_sequence = (
        next_sequence if isinstance(decision, SpeakerSelected) else None
      )
      # Decided under the lock: a question stored from now on cannot
      # count on this round's turns (see `question_feasible`).
      ctx.round_ending = isinstance(decision, EndRound)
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
    speaker = ctx.by_party[decision.party_id]
    addressed_by = None
    pending: list[Challenge] = []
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
    is_opening = decision.reason == 'opening'
    sequence = state['next_sequence']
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
    transcript = [
      i
      for i in await ctx.debates.list_interventions(ctx.debate_id)
      if i.sequence < sequence
    ]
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
      addressed_by=(
        None if addressed_by is None else ctx.by_party[addressed_by]
      ),
      challenges=_challenge_notes(ctx, pending, speaker.party.id, transcript),
    )
    documentary = config.grounding_mode == 'documentary'
    evidence: tuple[EvidencePassage, ...] = ()
    feedback: tuple[VerifiedClaim, ...] = ()
    if documentary:
      feedback = await ctx.feedback_candidates(coordinator.round_number)
      evidence = await retrieve_evidence(
        ctx.retrieval,
        build_retrieval_query(memory.topic, memory.query_context),
        debate_id=ctx.debate_id,
        round_number=coordinator.round_number,
        agent_id=speaker.party.id,
        logs=ctx.retrieval_logs,
        documents=ctx.documents,
        party_id=speaker.party.id,
      )
      messages = build_documentary_messages(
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
      )
    else:
      messages = build_intervention_messages(
        question=memory.topic,
        speaker=speaker,
        participants=ctx.participants,
        recent=recent,
        turn=turn,
        max_words=config.max_words_per_intervention,
        feedback=feedback,
        moderation=moderation,
        summary=summary,
      )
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
    await ctx.sink.publish(
      'intervention.started',
      ctx.debate_id,
      live.started_payload(),
      intervention_id=live.intervention_id,
    )
    ctx.live = live
    limiter = CorrectionStream(
      config.max_words_per_intervention,
      collect_after_limit=correctable > 0,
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

    events = ctx.llm.stream(request)
    read_to_end = True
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
              coordinator.round_number,
              speaker.party.id,
              request.max_tokens,
            )
          continue
        await emit(limiter.feed(event.text))
        if limiter.done:
          read_to_end = False
          break
    finally:
      await _close(events)
    if not limiter.truncated:
      await emit(limiter.finish())
    content = limiter.text
    requested = _requested_corrections(
      limiter, read_to_end, ctx.debate_id, live.intervention_id
    )
    scan = classify_mentions(
      content, coordinator.participants, speaker.party.id
    )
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
        agent_id=speaker.party.id,
        payload={
          'event': 'invalid_target',
          'acronym': invalid.acronym,
          'reason': invalid.reason,
        },
      )
    grounding: dict[str, Any] = {}
    if documentary:
      outcome = validate_citations(content, evidence)
      grounding = {
        'citations': outcome.citations,
        'evidence_status': outcome.evidence_status,
        'invalid_citation_markers': outcome.invalid_markers,
      }
    intervention = Intervention(
      id=live.intervention_id,
      debate_id=ctx.debate_id,
      round_number=coordinator.round_number,
      sequence=sequence,
      speaker_id=speaker.party.id,
      kind=live.kind,
      content=content,
      addressed_to=addressed_to,
      truncated=limiter.truncated,
      **grounding,
    )
    plan = None
    if ctx.challenges is not None:
      plan = plan_challenges(
        scan, intervention=intervention, transcript=transcript, pending=pending
      )
    await ctx.persist_intervention(
      intervention,
      requested,
      answers=None if answering is None else answering[0].id,
      challenges=plan,
    )
    updated = record_turn(
      coordinator,
      speaker.party.id,
      addressed_to,
      exchange_with=None if plan is None else plan.resolution.exchange_with,
      used_reply_request=plan is not None
      and plan.resolution.used_reply_request,
    )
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
    return {'decision': None, 'done': number >= config.rounds}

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
    if state['done']:
      return {}
    await ctx.begin_round(number + 1)
    return {
      'coordinator': start_round(coordinator, number + 1).model_dump(
        mode='json'
      ),
    }

  async def finish(state: DebateGraphState) -> dict[str, Any]:
    await ctx.set_status(DebateStatus.FINISHED)
    return {}

  def after_select(state: DebateGraphState) -> Literal['speak', 'end_round']:
    decision = state['decision'] or {}
    return (
      'speak' if decision.get('kind') == 'speaker_selected' else 'end_round'
    )

  def after_round(
    state: DebateGraphState,
  ) -> Literal['select_speaker', 'finish']:
    return 'finish' if state['done'] else 'select_speaker'

  graph = StateGraph(DebateGraphState)
  graph.add_node('initialize', initialize)
  graph.add_node('select_speaker', select_speaker)
  graph.add_node('speak', speak)
  graph.add_node('end_round', end_round)
  graph.add_node('fact_check', fact_check)
  graph.add_node('finish', finish)
  graph.add_edge(START, 'initialize')
  graph.add_edge('initialize', 'select_speaker')
  graph.add_conditional_edges(
    'select_speaker', after_select, ['speak', 'end_round']
  )
  graph.add_edge('speak', 'select_speaker')
  graph.add_edge('end_round', 'fact_check')
  graph.add_conditional_edges(
    'fact_check', after_round, ['select_speaker', 'finish']
  )
  graph.add_edge('finish', END)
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
  challenges each turn resolved (see `resolution_of`)."""
  stored: list[Challenge] = []
  if ctx.challenges is not None:
    stored = await ctx.challenges.list_for_debate(ctx.debate_id)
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


def _challenge_notes(
  ctx: DebateContext,
  pending: Sequence[Challenge],
  speaker_id: str,
  transcript: Sequence[Intervention],
) -> tuple[ChallengeNote, ...]:
  """The pending challenges addressed to the speaker, for its prompt."""
  sequences = {i.id: i.sequence for i in transcript}
  return tuple(
    ChallengeNote(
      source=ctx.by_party[c.source_agent_id],
      kind=c.kind,
      sequence=sequences.get(c.source_intervention_id),
    )
    for c in pending
    if not c.is_reply_request
    and c.target_agent_id == speaker_id
    and c.source_agent_id in ctx.by_party
  )


def _coordinator(state: DebateGraphState) -> CoordinatorState:
  if state['coordinator'] is None:
    raise RuntimeError('the debate graph was not initialized')
  return CoordinatorState.model_validate(state['coordinator'])
