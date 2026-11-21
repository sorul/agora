"""Hybrid conversational memory of one debate run.

Turns see the last `memory_recent_interventions` party turns in full
(`orchestration.memory`) and, with `memory_summary_enabled`, a
structured summary of the older ones (`agora.debate.summaries`,
`orchestration.summary`). `MemoryKeeper` owns that summary:

- `update` runs at the start of `select_speaker`, outside the transcript
  lock. It summarizes only when at least `batch` party turns left the
  recent window since the last stored version (valid or rejected, so a
  rejected batch is not retried on every turn). Its input is the latest
  valid summary's condensed lists plus only the turns after it (at most
  `MAX_BATCH_TURNS`), never the whole transcript. The call goes through
  the metered client (`agent_id` `summarizer`, purpose `summary`), so
  it is budget-guarded and its cost recorded under its `llm_call_id`.
- A malformed, empty or oversized answer, invented references for every
  item, a timeout, a budget refusal or a provider error stores a
  `rejected` version with its reason; the previous valid version stays
  in use. Any other failure is logged and ignored: the summary never
  stops a debate. A cancellation (pause, stop) always propagates.
- `digest` renders, for a turn, the latest valid summary (deterministic
  sections rebuilt from the current rows, categories re-checked) plus
  excerpts of the older turns it does not cover yet, bounded by
  `max_chars`; without a valid summary those excerpts are the fallback.

The latest versions are read from SQLite on first use, so a restarted
run continues from the latest valid version; debates without summaries
start from none.
"""

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from agora.billing.attribution import PURPOSE_SUMMARY, SUMMARIZER_AGENT_ID
from agora.billing.budget import BudgetExceededError
from agora.debate.models import Intervention
from agora.debate.ports import (
  ChallengeRepository,
  MemorySummaryRepository,
  UnitOfWork,
)
from agora.debate.summaries import (
  MemorySummary,
  MemorySummaryRecord,
  SummaryStatus,
)
from agora.llm.errors import LLMError, LLMTimeoutError
from agora.llm.ports import LLMClient, LLMRequest
from agora.observability import bind_log_context
from agora.orchestration.memory import select_turn_memory
from agora.orchestration.summary import (
  Grounded,
  Ledger,
  RenderContext,
  SummaryRejectedError,
  fit,
  ground_draft,
  ground_facts,
  merge,
  parse_draft,
  recategorize,
  render_excerpts,
  render_summary,
  summarizer_messages,
)
from agora.verification.ports import VerificationRepository

logger = logging.getLogger(__name__)

MAX_BATCH_TURNS = 16


@dataclass(frozen=True)
class SummaryConfig:
  """Per-run summarizer settings (see `Settings.memory_summary_*`)."""

  model: str
  batch: int = 4
  max_chars: int = 2000
  timeout_seconds: float = 20.0


@dataclass(frozen=True)
class SummaryOutcome:
  """A stored summary attempt and what validation did to it."""

  record: MemorySummaryRecord
  batch_size: int
  dropped: int = 0
  downgraded: int = 0
  trimmed: bool = False

  def trace(self) -> dict[str, Any]:
    record = self.record
    return {
      'version': record.version,
      'status': record.status.value,
      'reason': record.reason,
      'covers_through_sequence': record.covers_through_sequence,
      'chars': record.chars,
      'batch_size': self.batch_size,
      'dropped_items': self.dropped,
      'downgraded_items': self.downgraded,
      'trimmed': self.trimmed,
      'model': record.model,
      'llm_call_id': record.llm_call_id,
    }


@dataclass(frozen=True)
class MemoryDigest:
  """The memory section of one turn's prompt and its diagnostics."""

  text: str
  summary_version: int | None
  summary_chars: int
  excerpts: int
  truncations: int


class MemoryKeeper:
  """See the module doc."""

  def __init__(
    self,
    *,
    debate_id: str,
    initial_topic: str,
    acronyms: Mapping[str, str],
    repo: MemorySummaryRepository,
    transactions: UnitOfWork,
    llm: LLMClient,
    config: SummaryConfig,
    verifications: VerificationRepository | None = None,
    challenges: ChallengeRepository | None = None,
  ) -> None:
    self._debate_id = debate_id
    self._topic = initial_topic
    self._acronyms = dict(acronyms)
    self._repo = repo
    self._transactions = transactions
    self._llm = llm
    self.config = config
    self._verifications = verifications
    self._challenges = challenges
    self._loaded = False
    self._valid: MemorySummaryRecord | None = None
    self._last: MemorySummaryRecord | None = None

  async def latest(self) -> MemorySummaryRecord | None:
    """The latest valid version (read from SQLite once)."""
    await self._load()
    return self._valid

  async def _load(self) -> None:
    if self._loaded:
      return
    self._valid = await self._repo.latest_valid(self._debate_id)
    self._last = await self._repo.latest(self._debate_id)
    self._loaded = True

  def _older(
    self, transcript: Sequence[Intervention], recent_limit: int
  ) -> list[Intervention]:
    memory = select_turn_memory(
      transcript,
      initial_topic=self._topic,
      speaker_id='',
      recent_limit=recent_limit,
      directed=None,
    )
    return older_turns(transcript, memory.recent)

  async def _ledger(self) -> Ledger:
    claims = []
    corrections = []
    if self._verifications is not None:
      claims = await self._verifications.list_claims(self._debate_id)
      corrections = await self._verifications.list_corrections(self._debate_id)
    challenges = []
    if self._challenges is not None:
      challenges = await self._challenges.list_for_debate(self._debate_id)
    return Ledger(claims=claims, corrections=corrections, challenges=challenges)

  async def update(
    self,
    transcript: Sequence[Intervention],
    *,
    recent_limit: int,
    round_number: int,
  ) -> SummaryOutcome | None:
    """Summarize the turns that left the recent window, when due; the
    stored attempt, or `None` when nothing was due or it failed."""
    try:
      return await self._update(transcript, recent_limit, round_number)
    except Exception as error:
      logger.warning(
        'Memory summary update failed',
        extra={
          'event': 'memory.summary_failed',
          'debate_id': self._debate_id,
          'error_type': type(error).__name__,
        },
      )
      return None

  async def _update(
    self,
    transcript: Sequence[Intervention],
    recent_limit: int,
    round_number: int,
  ) -> SummaryOutcome | None:
    await self._load()
    older = self._older(transcript, recent_limit)
    since = 0 if self._last is None else self._last.covers_through_sequence
    if len([t for t in older if t.sequence > since]) < self.config.batch:
      return None
    previous = None if self._valid is None else self._valid.content
    base = (
      0
      if self._valid is None or previous is None
      else self._valid.covers_through_sequence
    )
    batch = [t for t in older if t.sequence > base][:MAX_BATCH_TURNS]
    through = batch[-1]
    ledger = await self._ledger()
    call_id = uuid4().hex
    version = 1 if self._last is None else self._last.version + 1
    record = MemorySummaryRecord(
      debate_id=self._debate_id,
      version=version,
      covers_through_intervention_id=through.id,
      covers_through_sequence=through.sequence,
      status=SummaryStatus.REJECTED,
      model=self.config.model,
      llm_call_id=call_id,
    )
    with bind_log_context(round_id=round_number, agent_id=SUMMARIZER_AGENT_ID):
      try:
        content = await self._call(
          previous, batch, ledger, call_id, round_number
        )
        summary, grounded, chars, trimmed = self._build(
          content, transcript, through.sequence, ledger, version
        )
      except SummaryRejectedError as error:
        rejected = record.model_copy(update={'reason': error.cause})
        await self._store(rejected)
        outcome = SummaryOutcome(rejected, batch_size=len(batch))
        self._log(outcome)
        return outcome
      valid = record.model_copy(
        update={
          'status': SummaryStatus.VALID,
          'content': summary,
          'chars': chars,
        }
      )
      await self._store(valid)
      outcome = SummaryOutcome(
        valid,
        batch_size=len(batch),
        dropped=grounded.dropped,
        downgraded=grounded.downgraded,
        trimmed=trimmed,
      )
      self._log(outcome)
      return outcome

  async def _call(
    self,
    previous: MemorySummary | None,
    batch: Sequence[Intervention],
    ledger: Ledger,
    call_id: str,
    round_number: int,
  ) -> str:
    request = LLMRequest(
      messages=summarizer_messages(
        previous=previous,
        batch=batch,
        acronyms=self._acronyms,
        ledger=ledger,
        max_chars=self.config.max_chars,
      ),
      model=self.config.model,
      max_tokens=self.config.max_chars // 2 + 256,
      temperature=0,
      metadata={
        'debate_id': self._debate_id,
        'agent_id': SUMMARIZER_AGENT_ID,
        'purpose': PURPOSE_SUMMARY,
        'round_number': str(round_number),
        'llm_call_id': call_id,
      },
    )
    try:
      async with asyncio.timeout(self.config.timeout_seconds):
        response = await self._llm.complete(request)
    except (TimeoutError, LLMTimeoutError) as error:
      raise SummaryRejectedError('llm_failed:timeout') from error
    except BudgetExceededError as error:
      raise SummaryRejectedError(f'llm_failed:{error.reason}') from error
    except LLMError as error:
      raise SummaryRejectedError('llm_failed:llm_error') from error
    return response.content

  def _build(
    self,
    content: str,
    transcript: Sequence[Intervention],
    through_sequence: int,
    ledger: Ledger,
    version: int,
  ) -> tuple[MemorySummary, Grounded, int, bool]:
    draft = parse_draft(content)
    range_turns = [
      t
      for t in transcript
      if t.is_party_turn and t.sequence <= through_sequence
    ]
    grounded = ground_draft(
      draft, range_turns=range_turns, acronyms=self._acronyms, ledger=ledger
    )
    facts = ground_facts(
      transcript,
      through_sequence=through_sequence,
      initial_topic=self._topic,
      ledger=ledger,
    )
    summary = merge(facts, grounded)
    if summary.item_count == 0:
      raise SummaryRejectedError('empty')
    fitted, chars, trimmed = fit(
      summary,
      self._render_context(transcript, through_sequence, version),
      self.config.max_chars,
    )
    return fitted, grounded, chars, trimmed

  def _render_context(
    self,
    transcript: Sequence[Intervention],
    through_sequence: int,
    version: int | None,
  ) -> RenderContext:
    return RenderContext(
      sequences={i.id: i.sequence for i in transcript},
      acronyms=self._acronyms,
      through_sequence=through_sequence,
      version=version,
    )

  async def _store(self, record: MemorySummaryRecord) -> None:
    async with self._transactions.transaction():
      await self._repo.add(record)
    self._last = record
    if record.status is SummaryStatus.VALID:
      self._valid = record

  def _log(self, outcome: SummaryOutcome) -> None:
    valid = outcome.record.status is SummaryStatus.VALID
    fields = {
      'event': 'memory.summary_updated' if valid else 'memory.summary_rejected',
      'debate_id': self._debate_id,
      **outcome.trace(),
    }
    if valid:
      logger.info('Memory summary updated', extra=fields)
    else:
      logger.warning('Memory summary rejected', extra=fields)

  async def digest(
    self,
    transcript: Sequence[Intervention],
    recent: Sequence[Intervention],
  ) -> MemoryDigest | None:
    """The memory section for a turn whose recent window is `recent`;
    `None` when no older turn exists."""
    older = older_turns(transcript, recent)
    if not older:
      return None
    await self._load()
    parts: list[str] = []
    record = self._valid
    covered = 0
    chars = 0
    version = None
    if record is not None and record.content is not None:
      covered = record.covers_through_sequence
      ledger = await self._ledger()
      facts = ground_facts(
        transcript,
        through_sequence=covered,
        initial_topic=self._topic,
        ledger=ledger,
      )
      summary = recategorize(merge(facts, _condensed(record.content)), ledger)
      text = render_summary(
        summary,
        self._render_context(transcript, covered, record.version),
      )
      parts.append(text)
      chars = len(text)
      version = record.version
    gap = [t for t in older if t.sequence > covered]
    excerpts, shown, truncations = render_excerpts(
      gap, self._acronyms, self.config.max_chars
    )
    if excerpts is not None:
      parts.append(excerpts)
    if not parts:
      return None
    return MemoryDigest(
      text='\n\n'.join(parts),
      summary_version=version,
      summary_chars=chars,
      excerpts=shown,
      truncations=truncations,
    )


def _condensed(summary: MemorySummary) -> Grounded:
  return Grounded(
    positions=summary.positions,
    agreements=summary.agreements,
    disagreements=summary.disagreements,
    open_questions=summary.open_questions,
  )


def older_turns(
  transcript: Sequence[Intervention], recent: Sequence[Intervention]
) -> list[Intervention]:
  """Party turns before the recent window (none without one)."""
  if not recent:
    return []
  floor = recent[0].sequence
  return [t for t in transcript if t.is_party_turn and t.sequence < floor]
