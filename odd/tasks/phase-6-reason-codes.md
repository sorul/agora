# Phase 6 reason-code catalogue (T5, S8)

User-facing reason and status codes the backend emits in diagnostics,
trace payloads, analytics, moderator command acks and debate
`status_reason`. Codes stay English in the API, logs and exports; T10
maps them to Spanish display labels in the frontend. A code built as
`prefix:detail` (for example `llm_failed:timeout`) should be labelled
from its prefix plus its detail. Free-text English descriptions (the
repetition `reason`, a coordinator `note`) are not codes.

| code | where emitted | meaning (English) |
| --- | --- | --- |
| `created` | debate `status` | Created, never started |
| `running` | debate `status` | Running |
| `pausing` | debate `status` | Pause requested; the turn in progress is being cut |
| `paused` | debate `status` | Paused, resumable |
| `awaiting_verification` | debate `status` | Waiting for the moderator to retry or skip a failed verification |
| `interrupted` | debate `status` | Interrupted by a server crash or shutdown |
| `stopped` | debate `status` | Stopped by the moderator (completed, D2) |
| `finished` | debate `status` | Finished (legacy terminal status) |
| `failed` | debate `status` | Failed |
| `moderator_pause` | `status_reason`; verification `error` | The moderator paused the debate |
| `auto_pause` | `status_reason` | Automatic pause after an intervention |
| `moderator_ended` | `status_reason`; coordinator end reason | The moderator closed the round |
| `moderator_message` | `status_reason` (transient) | A moderator message cut the turn in progress |
| `moderator_stop` | `status_reason`; round cancel `reason` | The moderator stopped the debate |
| `server_shutdown` | `status_reason` | Stopped/interrupted by a server shutdown |
| `server_crash` | `status_reason` | Interrupted by a server crash (recovered at startup) |
| `server_crash:checkpoint_mismatch` | `status_reason` | Crash whose checkpoint does not match the stored transcript; not resumable |
| `verification_failed` | `status_reason` | Round verification failed; awaiting the moderator's decision |
| `budget_exhausted` | `status_reason`; `budget_paused.reason`; `openings_batch.reason`; command code | The remaining budget does not cover the next call |
| `pricing_unavailable` | `status_reason`; `budget_paused.reason`; `openings_batch.reason` | No price is known for the model, so its cost cannot be bounded |
| `llm_timeout` | `status_reason`; `execution_failed.reason` | The language model timed out |
| `llm_authentication` | `status_reason`; `execution_failed.reason` | The language model provider rejected the credentials |
| `llm_rate_limit` | `status_reason`; `execution_failed.reason` | The provider's rate limit was hit |
| `llm_provider_error` | `status_reason`; `execution_failed.reason` | The language model provider failed |
| `internal_error` | `status_reason`; `execution_failed.reason`; verification `error` | Unexpected internal error |
| `execution_failed` | parallel opening failure reason | A parallel opening call failed; the party opens later |
| `parallel_opening` | `execution_failed.stage` | Stage that failed: a parallel opening |
| `debate_not_found` | command code | The debate does not exist |
| `invalid_message` | command code | Malformed WebSocket message |
| `invalid_payload` | command code | Invalid command data |
| `invalid_recipient` | command code | The recipient is not a participating party |
| `invalid_reference` | command code | The referenced intervention is not a party turn of this debate |
| `already_running` | command code | The debate is already running |
| `not_startable` | command code | Only a newly created debate can start |
| `not_running` | command code | The debate is not running |
| `not_resumable` | command code | Only a paused or recoverably interrupted debate can resume |
| `not_awaiting_verification` | command code | The debate is not waiting for a verification decision |
| `budget_below_committed` | command code | The new budget is below the cost already committed |
| `stale_command` | command code | The debate status changed since the command was sent |
| `command_interrupted` | command code | The server restarted before confirming the command |
| `accepted` | `moderator_command.outcome`; command status | Command applied |
| `rejected` | `moderator_command.outcome`; command status; memory summary status | Command (or summary) rejected |
| `pending` | command status (diagnostic export); ledger; challenge; question; round verification | Not settled yet |
| `moderator_priority` | `speaker_selected.reason` | A moderator directive chose the speaker |
| `pending_reply` | `speaker_selected.reason` | The speaker owes a reply to a challenge |
| `reply_request` | `speaker_selected.reason` | The speaker was asked to reply |
| `opening` | `speaker_selected.reason` | Opening statement |
| `balance` | `speaker_selected.reason` | Balance of speaking turns |
| `balance_llm` | `speaker_selected.reason` | A balance tie broken by the coordinator LLM |
| `all_spoke` | coordinator end reason | Every party spoke this round |
| `no_eligible_speaker` | coordinator end reason | No party can speak |
| `no_rule_matched` | coordinator end reason | No coordination rule applied |
| `answered_challenge` | `speaker_selected.ambiguity.signals` | Signal: a challenge was answered this round |
| `open_contradiction` | `speaker_selected.ambiguity.signals` | Signal: a contradicted claim is still open |
| `topic_changed` | ambiguity signal; challenge drop `reason`; trace kind | The topic changed |
| `repetition` | ambiguity signal; trace kind | Signal: a repetition was flagged |
| `llm_skipped:disabled` | `speaker_selected.fallback_reason` | Coordinator LLM disabled |
| `llm_skipped:call_cap` | `speaker_selected.fallback_reason` | Coordinator LLM call cap reached |
| `llm_failed:<detail>` | `speaker_selected.fallback_reason`; memory summary `reason` | The LLM call failed; detail `timeout`, `llm_error`, `error`, `budget_exhausted`, `pricing_unavailable` |
| `llm_rejected:<cause>` | `speaker_selected.fallback_reason` | The LLM reply was rejected; cause `malformed`, `unknown_speaker`, `ineligible_speaker`, `missing_reason`, `reason_too_long` |
| `malformed` | reply/summary rejection cause | Unparseable LLM reply |
| `unknown_speaker` | coordinator rejection cause | The LLM named an unknown party |
| `ineligible_speaker` | coordinator rejection cause | The LLM named a party that may not speak now |
| `missing_reason` | coordinator rejection cause | The LLM gave no operational reason |
| `reason_too_long` | coordinator rejection cause | The LLM reason exceeded its limit |
| `empty` | memory summary `reason`; ingestion error | Empty summary (or empty document) |
| `schema_invalid` | memory summary `reason` | The summary did not match its schema |
| `over_limit` | memory summary `reason` | The summary exceeded its size limit |
| `valid` | memory summary status | Valid summary |
| `expired` | challenge status / event | A challenge expired without reply |
| `dropped` | challenge status / event | A challenge was dropped |
| `answered` | challenge status; question status | Answered |
| `invalid_target` | challenge event | A challenge named an invalid target |
| `unknown` | `invalid_target.reason` | The challenged party is unknown |
| `self` | `invalid_target.reason` | A party challenged itself |
| `no_reply` | challenge `reason` | Expired: no reply in time |
| `debate_finished` | challenge `reason` | Closed because the debate ended |
| `repeated_answered` | challenge `reason` | Dropped: repeats an answered challenge |
| `exact` | repetition `kind` | Exact repeat |
| `near_duplicate` | repetition `kind` | Near-duplicate intervention |
| `circular_exchange` | repetition `kind` | Circular exchange |
| `repeated_challenge` | repetition `kind` | Repeats an answered challenge |
| `cancelled` | question status; round status; round verification | Cancelled |
| `unanswerable` | question status | No turns left to answer |
| `debate_stopped` | question resolution `reason` | Cancelled: the debate was stopped |
| `debate_failed` | question resolution `reason` | Cancelled: the debate failed |
| `no_turns_left` | question resolution `reason` | Unanswerable: no turns left |
| `completed` | round status; round verification | Completed |
| `paused` | round verification status | Verification paused |
| `not_applicable` | round verification status | Fact-checking disabled for the debate |
| `skipped` | round verification status | Verification failed and the moderator continued without it |
| `timeout` | verification `error`; `llm_failed` detail | Timed out |
| `budget` | verification `error` | Verification stopped by the budget |
| `external_source_disabled` | verification `error` | An external source was required but external sources are disabled |
| `not_configured` | `retrieval.error` | No retrieval service configured |
| `supported` / `contradicted` / `insufficient_evidence` / `not_verifiable` | claim verdict | Verification verdicts |
| `actual` | ledger `accounting_status` | Provider-reported usage, priced by Agora |
| `estimated` | ledger `accounting_status` | Agora estimate (no reported usage) |
| `incomplete` | ledger `accounting_status` | Failed, cancelled, timed-out or crash-cut call |
| `provider_billed_cost` | analytics `unavailable` | Provider invoices are not stored |
| `failed_vs_cancelled_split` | analytics `unavailable` | Failed and cancelled calls share one ledger status |
| `speaker_selected` | trace kind / diagnostics | Coordinator decision |
| `moderator_command` | trace kind / diagnostics | Moderator command settled |
| `challenge` | trace kind / diagnostics | Challenge event |
| `retrieval` | trace kind / diagnostics | Document retrieval |
| `verification` | trace kind / diagnostics | Fact-check attempt |
| `memory_updated` | trace kind / diagnostics | Memory summary attempt |
| `budget_paused` | trace kind / diagnostics | Paused by the budget |
| `execution_failed` | trace kind / diagnostics | Execution failure |
| `openings_batch` | trace kind / diagnostics | Parallel openings batch (`started`, `completed`, `fallback`) |
| `corrupted` / `unsupported` / `scanned` / `too_large` / `embedding_failed` / `index_failed` | document ingestion error | Document could not be indexed |
| `primary_source` / `official_statistics` / `legislation` / `party_publication` / `journalism` / `opinion` | external source `source_kind` (`unknown` above when unclassified) | Kind of an external web source; never implies the content is true |
| `external_only` | finding `flags` | The verdict rests only on external web sources |
| `already_promoted` | promote `409` `detail.type` | The external source is already in the local corpus |
| `duplicate` | upload / promote `409` `detail.type` | The same content is stored as another document |
| `upload` / `web` | document `origin` | Uploaded by the user / external source promoted to the local corpus |
