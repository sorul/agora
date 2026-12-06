"""Ordered schema migrations. Migration N sets `PRAGMA user_version = N`.

Never edit a released migration; append a new one instead.
"""

MIGRATIONS: tuple[str, ...] = (
  """
  CREATE TABLE debates (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    party_ids TEXT NOT NULL,
    config TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
  );

  CREATE TABLE interventions (
    id TEXT PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    round_number INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    speaker_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    addressed_to TEXT NOT NULL,
    citations TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (debate_id, sequence)
  );

  CREATE INDEX idx_interventions_debate_sequence
    ON interventions (debate_id, sequence);
  """,
  # 2: personas catalog, ordered participants (replacing the JSON column),
  # rounds, cost ledger, status reason, and the token-to-word config limit.
  # Old `max_intervention_tokens` values become words at ~1.6 tokens/word.
  """
  CREATE TABLE parties (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    acronym TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL,
    is_fictional INTEGER NOT NULL
  );

  CREATE TABLE spokespersons (
    id TEXT PRIMARY KEY,
    party_id TEXT NOT NULL UNIQUE
      REFERENCES parties (id) ON DELETE CASCADE,
    display_name TEXT NOT NULL,
    communication_style TEXT NOT NULL,
    rhetorical_traits TEXT NOT NULL,
    model TEXT
  );

  CREATE TABLE debate_participants (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    party_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (debate_id, party_id),
    UNIQUE (debate_id, position)
  );

  INSERT INTO debate_participants (debate_id, party_id, position)
    SELECT debates.id, party.value, CAST(party.key AS INTEGER)
    FROM debates, json_each(debates.party_ids) AS party;

  ALTER TABLE debates DROP COLUMN party_ids;
  ALTER TABLE debates ADD COLUMN status_reason TEXT;

  UPDATE debates
    SET config = json_remove(
      json_set(
        config,
        '$.max_words_per_intervention',
        max(20, min(2000, CAST(round(
          json_extract(config, '$.max_intervention_tokens') / 1.6
        ) AS INTEGER)))
      ),
      '$.max_intervention_tokens'
    )
    WHERE json_type(config, '$.max_intervention_tokens') IS NOT NULL;

  CREATE TABLE rounds (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    PRIMARY KEY (debate_id, number)
  );

  CREATE TABLE cost_records (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    agent_id TEXT NOT NULL,
    round_number INTEGER NOT NULL,
    intervention_id TEXT,
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    cost_eur TEXT NOT NULL,
    estimated INTEGER NOT NULL,
    pricing_source TEXT NOT NULL,
    created_at TEXT NOT NULL
  );

  CREATE INDEX idx_cost_records_debate ON cost_records (debate_id);
  """,
  # 3: write-ahead LLM call ledger. Each call owns one row (`call_id`)
  # whose `accounting_status` moves from `pending` to `actual`,
  # `estimated` or `incomplete`. Legacy rows keep their meaning.
  """
  ALTER TABLE cost_records ADD COLUMN call_id TEXT;
  ALTER TABLE cost_records
    ADD COLUMN accounting_status TEXT NOT NULL DEFAULT 'actual';

  UPDATE cost_records
    SET call_id = 'legacy-' || id,
      accounting_status =
        CASE WHEN estimated THEN 'estimated' ELSE 'actual' END;

  CREATE UNIQUE INDEX idx_cost_records_call_id ON cost_records (call_id);
  """,
  # 4: interventions cut at the word limit while streaming.
  """
  ALTER TABLE interventions
    ADD COLUMN truncated INTEGER NOT NULL DEFAULT 0;
  """,
  # 5: durable event ordering. High water of the event `seq` values
  # reserved per debate (hi/lo blocks), and the `seq` of each
  # intervention's `intervention.completed` event (NULL for older rows).
  """
  CREATE TABLE debate_event_sequences (
    debate_id TEXT PRIMARY KEY,
    high_water INTEGER NOT NULL
  );

  ALTER TABLE interventions ADD COLUMN event_seq INTEGER;
  """,
  # 6: Phase 2 knowledge. Ingested documents (metadata only; vectors live
  # in Qdrant), validated citations per intervention (`document_id` is not
  # a foreign key so removing a document keeps historical citations),
  # grounding outcome per intervention and retrieval diagnostics that never
  # store query or passage text.
  """
  CREATE TABLE documents (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    party_id TEXT,
    source_type TEXT NOT NULL,
    format TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    error_message TEXT,
    page_count INTEGER,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    embedding_space TEXT,
    ingested_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
  );

  CREATE INDEX idx_documents_content_hash ON documents (content_hash);
  CREATE INDEX idx_documents_party ON documents (party_id);

  CREATE TABLE intervention_citations (
    intervention_id TEXT NOT NULL
      REFERENCES interventions (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    document_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    page INTEGER,
    section TEXT,
    excerpt TEXT NOT NULL,
    PRIMARY KEY (intervention_id, position)
  );

  ALTER TABLE interventions ADD COLUMN evidence_status TEXT;
  ALTER TABLE interventions
    ADD COLUMN invalid_citation_markers TEXT NOT NULL DEFAULT '[]';

  CREATE TABLE retrieval_logs (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    round_number INTEGER NOT NULL,
    agent_id TEXT NOT NULL,
    query_sha256 TEXT NOT NULL,
    query_length INTEGER NOT NULL,
    result_count INTEGER NOT NULL,
    top_score REAL,
    chunk_ids TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    created_at TEXT NOT NULL
  );

  CREATE INDEX idx_retrieval_logs_debate ON retrieval_logs (debate_id);
  """,
  # 7: Phase 2.1 party identity. Application-defined `#RRGGBB` color
  # (NULL for parties stored before, shown with a neutral fallback) and
  # the party's position in its catalog, used to list it.
  """
  ALTER TABLE parties ADD COLUMN color TEXT;
  ALTER TABLE parties
    ADD COLUMN catalog_order INTEGER NOT NULL DEFAULT 0;
  """,
  # 8: Phase 3 fact-checking. One state row per verified round, the
  # claims extracted from its interventions with their verdict columns
  # (NULL while unverified), the evidence passages each verdict relies on
  # (`document_id` is not a foreign key, like citations) and a cache of
  # verifier outcomes keyed by claim, model, prompt and evidence.
  """
  CREATE TABLE round_verifications (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    round_number INTEGER NOT NULL,
    status TEXT NOT NULL,
    model TEXT,
    error TEXT,
    claim_count INTEGER NOT NULL DEFAULT 0,
    cost_eur TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    PRIMARY KEY (debate_id, round_number)
  );

  CREATE TABLE claims (
    id TEXT PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    round_number INTEGER NOT NULL,
    position INTEGER NOT NULL,
    intervention_id TEXT NOT NULL
      REFERENCES interventions (id) ON DELETE CASCADE,
    speaker_id TEXT NOT NULL,
    party_id TEXT,
    target_party_id TEXT,
    kind TEXT NOT NULL,
    quote TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT,
    explanation TEXT,
    uncertainty TEXT,
    model TEXT,
    cache_key TEXT,
    from_cache INTEGER NOT NULL DEFAULT 0,
    verified_at TEXT,
    UNIQUE (debate_id, round_number, position)
  );

  CREATE TABLE claim_evidence (
    claim_id TEXT NOT NULL REFERENCES claims (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    marker TEXT NOT NULL,
    document_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    party_id TEXT,
    excerpt TEXT NOT NULL,
    relation TEXT NOT NULL,
    PRIMARY KEY (claim_id, position)
  );

  CREATE TABLE verification_cache (
    cache_key TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    explanation TEXT NOT NULL,
    uncertainty TEXT NOT NULL,
    evidence TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
  );
  """,
  # 9: Phase 3.1 verification retries. `attempt` numbers the latest run of
  # a round verification (rows stored before keep 1). One history row per
  # attempt with its own outcome and cost; rows verified before this
  # migration have no history (their single attempt is the state row).
  """
  ALTER TABLE round_verifications
    ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1;

  CREATE TABLE verification_attempts (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    round_number INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    cost_eur TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE (debate_id, round_number, attempt)
  );
  """,
  # 10: Phase 3.1 persistent feedback. What the responsible speaker did
  # about a contradicted claim (`open`, `acknowledged`, `corrected`), set
  # only by an explicit marker in one of its later interventions; claims
  # stored before stay `open`.
  """
  ALTER TABLE claims
    ADD COLUMN resolution TEXT NOT NULL DEFAULT 'open';
  ALTER TABLE claims ADD COLUMN resolved_by_intervention_id TEXT;
  ALTER TABLE claims ADD COLUMN resolved_at TEXT;
  """,
  # 11: Phase 3.1 document dates and versions. Optional publication and
  # effective dates (ISO `YYYY-MM-DD`), version label and source title of
  # a document, edited without re-embedding; rows stored before keep NULL
  # (unknown, never inferred). Claims gain deterministic review flags and
  # their evidence a snapshot of the document's date and version at
  # verification time (NULL for evidence stored before).
  """
  ALTER TABLE documents ADD COLUMN publication_date TEXT;
  ALTER TABLE documents ADD COLUMN effective_date TEXT;
  ALTER TABLE documents ADD COLUMN document_version TEXT;
  ALTER TABLE documents ADD COLUMN source_title TEXT;
  ALTER TABLE documents ADD COLUMN metadata_updated_at TEXT;

  ALTER TABLE claims ADD COLUMN flags TEXT NOT NULL DEFAULT '[]';
  ALTER TABLE claim_evidence ADD COLUMN publication_date TEXT;
  ALTER TABLE claim_evidence ADD COLUMN document_version TEXT;
  ALTER TABLE verification_cache
    ADD COLUMN flags TEXT NOT NULL DEFAULT '[]';
  """,
  # 12: Phase 4 moderator command protocol. One row per settled command
  # sent with a client `command_id`, unique per debate, so a duplicate id
  # replays the stored ack instead of applying the command again. The new
  # `pausing` debate status needs no migration (statuses are TEXT).
  """
  CREATE TABLE moderator_commands (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    command_id TEXT NOT NULL,
    type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    code TEXT,
    message TEXT,
    created_at TEXT NOT NULL,
    settled_at TEXT NOT NULL,
    UNIQUE (debate_id, command_id)
  );
  """,
  # 13: Phase 4 moderator messages. Moderator rows live in `interventions`
  # (`speaker_id` 'moderator', kind `moderator` or `topic_change`; kinds
  # are TEXT, so the new kind needs no change). A message records what it
  # asks for and, optionally, the party intervention it is about; rows
  # stored before keep NULL.
  """
  ALTER TABLE interventions ADD COLUMN message_kind TEXT;
  ALTER TABLE interventions ADD COLUMN refers_to_intervention_id TEXT;
  """,
  # 14: Phase 4 budget changes. History of the moderator's `set_budget`
  # commands; the current limit stays in `debates.config.max_cost_eur`.
  # Amounts are decimal text, like the cost ledger.
  """
  CREATE TABLE budget_changes (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    previous_eur TEXT NOT NULL,
    new_eur TEXT NOT NULL,
    committed_eur TEXT NOT NULL,
    command_id TEXT,
    created_at TEXT NOT NULL
  );
  CREATE INDEX budget_changes_debate ON budget_changes (debate_id, id);
  """,
  # 15: Phase 4 natural-language corrections. Correction markers are no
  # longer part of `content`; which intervention corrects (`corrected`)
  # or acknowledges (`acknowledged`) which contradicted claim is stored
  # here instead. `debate_id` lists a debate's rows without a join.
  # `claim_id` has no foreign key on purpose: re-saving a round deletes
  # and re-inserts its claims under the same ids, which must not drop the
  # relationship. Interventions stored before keep their markers in
  # `content` and get no rows (no backfill; their claims were resolved
  # back then). No AUTOINCREMENT: ordered by the implicit rowid.
  """
  CREATE TABLE intervention_corrections (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    intervention_id TEXT NOT NULL
      REFERENCES interventions (id) ON DELETE CASCADE,
    claim_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('corrected', 'acknowledged')),
    created_at TEXT NOT NULL,
    UNIQUE (intervention_id, claim_id)
  );
  CREATE INDEX intervention_corrections_debate
    ON intervention_corrections (debate_id);
  """,
  # 16: Phase 4.1 pending moderator commands. A command whose effect runs
  # a task is stored `pending` before the effect and settled after it;
  # `observed_status` is the debate status it was validated against, for
  # startup recovery. SQLite cannot alter a CHECK, so the table is
  # rebuilt; settled rows are copied unchanged (`observed_status` NULL).
  """
  CREATE TABLE moderator_commands_v16 (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    command_id TEXT NOT NULL,
    type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL
      CHECK (status IN ('pending', 'accepted', 'rejected')),
    code TEXT,
    message TEXT,
    created_at TEXT NOT NULL,
    settled_at TEXT NOT NULL,
    observed_status TEXT,
    UNIQUE (debate_id, command_id)
  );
  INSERT INTO moderator_commands_v16 (debate_id, command_id, type, payload,
    status, code, message, created_at, settled_at)
  SELECT debate_id, command_id, type, payload, status, code, message,
    created_at, settled_at
  FROM moderator_commands ORDER BY rowid;
  DROP TABLE moderator_commands;
  ALTER TABLE moderator_commands_v16 RENAME TO moderator_commands;
  """,
  # 17: Phase 4.1 directed questions. One row per moderator message
  # addressed to one participating party, written in the transaction of
  # its moderator row; it ends `answered` (by one party turn), `cancelled`
  # (debate stopped or failed) or `unanswerable` (debate finished). The
  # backfill follows the transcript rule used before: a message counts as
  # answered by the first later turn of its target; unanswered ones stay
  # `pending` in a live debate and get their terminal outcome otherwise.
  """
  CREATE TABLE directed_questions (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    moderator_intervention_id TEXT NOT NULL UNIQUE
      REFERENCES interventions (id) ON DELETE CASCADE,
    target_party TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
      status IN ('pending', 'answered', 'cancelled', 'unanswerable')
    ),
    response_intervention_id TEXT REFERENCES interventions (id),
    reason TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
  );
  CREATE INDEX directed_questions_debate_status
    ON directed_questions (debate_id, status);
  INSERT INTO directed_questions (debate_id, moderator_intervention_id,
    target_party, status, response_intervention_id, reason, created_at,
    resolved_at)
  SELECT q.debate_id, q.id, q.target,
    CASE
      WHEN r.id IS NOT NULL THEN 'answered'
      WHEN q.status = 'finished' THEN 'unanswerable'
      WHEN q.status IN ('stopped', 'failed') THEN 'cancelled'
      ELSE 'pending'
    END,
    r.id,
    CASE
      WHEN r.id IS NOT NULL THEN NULL
      WHEN q.status = 'finished' THEN 'no_turns_left'
      WHEN q.status = 'stopped' THEN 'debate_stopped'
      WHEN q.status = 'failed' THEN 'debate_failed'
    END,
    q.created_at,
    CASE
      WHEN r.id IS NOT NULL THEN r.created_at
      WHEN q.status IN ('finished', 'stopped', 'failed')
        THEN strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')
    END
  FROM (
    SELECT m.id, m.debate_id, m.sequence, m.created_at, d.status,
      json_extract(m.addressed_to, '$[0]') AS target
    FROM interventions m JOIN debates d ON d.id = m.debate_id
    WHERE m.kind = 'moderator'
      AND json_valid(m.addressed_to)
      AND json_array_length(m.addressed_to) = 1
  ) AS q
  LEFT JOIN interventions r ON r.id = (
    SELECT p.id FROM interventions p
    WHERE p.debate_id = q.debate_id AND p.speaker_id = q.target
      AND p.sequence > q.sequence
      AND p.kind NOT IN ('moderator', 'topic_change')
    ORDER BY p.sequence LIMIT 1
  )
  WHERE EXISTS (
    SELECT 1 FROM debate_participants dp
    WHERE dp.debate_id = q.debate_id AND dp.party_id = q.target
  )
  ORDER BY q.debate_id, q.sequence;
  """,
  # 18: diagnostic event trace (operational, separate from the transcript).
  # AUTOINCREMENT keeps ids strictly increasing, so they order a debate's
  # events even across deletions. Older debates simply have no events.
  """
  CREATE TABLE debate_trace_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    round_number INTEGER,
    intervention_id TEXT,
    agent_id TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
  );
  CREATE INDEX debate_trace_events_debate
    ON debate_trace_events (debate_id, id);
  """,
  # 19: latency of each LLM call (ms), for the per-agent/per-purpose usage
  # statistics. Nullable: pending rows and older rows have none.
  """
  ALTER TABLE cost_records ADD COLUMN latency_ms INTEGER;
  """,
  # 20: direct challenges between parties (see `agora.debate.challenges`),
  # written with the turn they come from. Older debates simply have none:
  # their mentions are not backfilled (the coordinator never needed them
  # across rounds before).
  """
  CREATE TABLE challenges (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    source_intervention_id TEXT NOT NULL
      REFERENCES interventions (id) ON DELETE CASCADE,
    source_agent_id TEXT NOT NULL,
    target_agent_id TEXT NOT NULL,
    target_intervention_id TEXT REFERENCES interventions (id),
    kind TEXT NOT NULL CHECK (
      kind IN ('challenge', 'question', 'clarification', 'reply_request')
    ),
    status TEXT NOT NULL CHECK (
      status IN ('pending', 'answered', 'expired', 'dropped')
    ),
    round_number INTEGER NOT NULL,
    resolved_by_intervention_id TEXT REFERENCES interventions (id),
    resolved_round INTEGER,
    reason TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
  );
  CREATE INDEX challenges_debate_status ON challenges (debate_id, status);
  """,
  # 21: versions of each debate's conversational memory summary (see
  # `agora.debate.summaries`). Every attempt gets the next version; a
  # rejected one keeps no content. Older debates simply have none: their
  # turns fall back to transcript excerpts until a summary is made.
  """
  CREATE TABLE memory_summaries (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    covers_through_intervention_id TEXT,
    covers_through_sequence INTEGER NOT NULL,
    content TEXT,
    chars INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('valid', 'rejected')),
    reason TEXT,
    model TEXT,
    llm_call_id TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (debate_id, version)
  );
  """,
  # 22: repetition flags of party turns (see `agora.debate.repetition`),
  # written in a short transaction after the flagged turn. Older debates
  # simply have none: their turns are never re-checked.
  """
  CREATE TABLE repetition_flags (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    intervention_id TEXT NOT NULL
      REFERENCES interventions (id) ON DELETE CASCADE,
    speaker_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (
      kind IN (
        'exact', 'near_duplicate', 'circular_exchange', 'repeated_challenge'
      )
    ),
    ngram_score REAL,
    embedding_score REAL,
    compared_intervention_id TEXT REFERENCES interventions (id),
    counterpart_id TEXT,
    challenge_id INTEGER,
    after_topic_change INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
  );
  CREATE INDEX repetition_flags_debate
    ON repetition_flags (debate_id, intervention_id);
  """,
  # 23: raw claim-extraction replies keyed by a hash of the exact prompt
  # (see `agora.verification.ports.ExtractionCache`), so a retried or
  # resumed verification over unchanged interventions does not call the
  # extractor again. Only parsed replies are stored.
  """
  CREATE TABLE claim_extraction_cache (
    cache_key TEXT PRIMARY KEY,
    output TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
  );
  """,
  # 24: Phase 6 debate titles. A moderator-editable name; new debates get
  # `Debate DD/MM/YYYY HH:MM` of their local creation time
  # (`agora.debate.models.default_title`), and rows stored before get the
  # same title derived from their `created_at`.
  """
  ALTER TABLE debates ADD COLUMN title TEXT NOT NULL DEFAULT '';
  UPDATE debates
    SET title = 'Debate '
      || strftime('%d/%m/%Y %H:%M', created_at, 'localtime');
  """,
  # 25: Phase 6 citation traceability. Each citation snapshots the cited
  # document's metadata when written, so exports stay meaningful after the
  # document is removed; rows stored before take it from the documents
  # that still exist (the others keep `NULL`).
  """
  ALTER TABLE intervention_citations ADD COLUMN source_title TEXT;
  ALTER TABLE intervention_citations ADD COLUMN effective_date TEXT;
  ALTER TABLE intervention_citations ADD COLUMN publication_date TEXT;
  ALTER TABLE intervention_citations ADD COLUMN document_version TEXT;
  UPDATE intervention_citations
    SET source_title = d.source_title,
      effective_date = d.effective_date,
      publication_date = d.publication_date,
      document_version = d.document_version
    FROM documents d
    WHERE d.id = intervention_citations.document_id;
  """,
  # 26: Phase 6 application settings. Only the moderator's explicit
  # overrides of whitelisted, non-sensitive settings (`agora.settings_
  # store`): key -> JSON value. Environment values and credentials are
  # never stored here.
  """
  CREATE TABLE app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
  );
  """,
  # 27: Phase 6 external evidence (`agora.search`), kept apart from the
  # document corpus and never indexed. `external_sources` holds each
  # source exactly as first retrieved in a debate (stable id = hash of
  # the canonical URL); `external_searches` logs every launched search
  # (the dedup key is `query_hash`; `source_ids` is a JSON array of the
  # results; `cost_call_id` is its last ledger row). Both cascade from
  # `debates`.
  """
  CREATE TABLE external_sources (
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    publisher TEXT NOT NULL,
    published_date TEXT,
    last_updated TEXT,
    retrieved_at TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    source_kind TEXT NOT NULL CHECK (
      source_kind IN (
        'primary_source', 'official_statistics', 'legislation',
        'party_publication', 'journalism', 'opinion', 'unknown'
      )
    ),
    provider TEXT NOT NULL,
    query_hash TEXT NOT NULL,
    PRIMARY KEY (debate_id, source_id)
  );

  CREATE TABLE external_searches (
    id INTEGER PRIMARY KEY,
    debate_id TEXT NOT NULL REFERENCES debates (id) ON DELETE CASCADE,
    query TEXT NOT NULL,
    query_hash TEXT NOT NULL,
    scope TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    status TEXT NOT NULL
      CHECK (status IN ('completed', 'failed', 'cancelled')),
    result_count INTEGER NOT NULL DEFAULT 0,
    dropped_count INTEGER NOT NULL DEFAULT 0,
    source_ids TEXT NOT NULL DEFAULT '[]',
    cost_call_id TEXT,
    error TEXT,
    created_at TEXT NOT NULL
  );
  CREATE INDEX external_searches_debate_query
    ON external_searches (debate_id, query_hash);
  """,
  # 28: Phase 6 external citations. `intervention_external_citations`
  # lists the external sources an intervention cited (`marker` `W1`..,
  # per turn) and `claim_external_evidence` those a verdict relied on
  # (with their `relation`); both point at the debate's stored source
  # (its exact first retrieval, so a historical citation stays
  # inspectable) and cascade from the intervention / claim and from
  # `external_sources` (itself cascading from `debates`).
  """
  CREATE TABLE intervention_external_citations (
    intervention_id TEXT NOT NULL
      REFERENCES interventions (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    marker TEXT NOT NULL,
    debate_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    PRIMARY KEY (intervention_id, position),
    FOREIGN KEY (debate_id, source_id)
      REFERENCES external_sources (debate_id, source_id) ON DELETE CASCADE
  );
  CREATE INDEX intervention_external_citations_source
    ON intervention_external_citations (debate_id, source_id);

  CREATE TABLE claim_external_evidence (
    claim_id TEXT NOT NULL REFERENCES claims (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    marker TEXT NOT NULL,
    debate_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    relation TEXT NOT NULL
      CHECK (relation IN ('supports', 'contradicts', 'context')),
    PRIMARY KEY (claim_id, position),
    FOREIGN KEY (debate_id, source_id)
      REFERENCES external_sources (debate_id, source_id) ON DELETE CASCADE
  );
  CREATE INDEX claim_external_evidence_source
    ON claim_external_evidence (debate_id, source_id);
  """,
  # 29: Phase 6 document origin. `upload` for every document the user
  # uploaded (all rows stored before); `web` for an external source the
  # user explicitly promoted to the local corpus, with its URL and
  # `origin_ref` (`<debate_id>/<source_id>`: one promotion per debate
  # source). Set when the row is inserted, never by a re-save.
  """
  ALTER TABLE documents ADD COLUMN origin TEXT NOT NULL DEFAULT 'upload'
    CHECK (origin IN ('upload', 'web'));
  ALTER TABLE documents ADD COLUMN origin_url TEXT;
  ALTER TABLE documents ADD COLUMN origin_ref TEXT;
  CREATE INDEX documents_origin_ref ON documents (origin_ref);
  """,
  # 30: Phase 6.1 reliability.
  # - `cost_records.end_reason`: why each call ended (`agora.billing.
  #   models.CallEndReason`); rows stored before keep `NULL` (unknown).
  # - `intervention_citations.marker`: the `F<n>` marker the turn used
  #   for the citation; rows stored before keep `NULL` (their marker is
  #   inferred from the content when read for display or export).
  # - Challenges still pending in a terminal debate (older versions only
  #   closed them on `finished`) expire as the terminal status change
  #   now does (`agora.debate.challenges.TERMINAL_REASONS`). Only
  #   `pending` rows of `stopped`, `finished` or `failed` debates move.
  """
  ALTER TABLE cost_records ADD COLUMN end_reason TEXT;
  ALTER TABLE intervention_citations ADD COLUMN marker TEXT;
  UPDATE challenges
    SET status = 'expired',
      reason = CASE d.status
        WHEN 'stopped' THEN 'debate_stopped'
        WHEN 'finished' THEN 'debate_finished'
        ELSE 'debate_failed'
      END,
      resolved_at = strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'),
      resolved_round = (
        SELECT MAX(r.number) FROM rounds r
        WHERE r.debate_id = challenges.debate_id
      )
    FROM debates d
    WHERE d.id = challenges.debate_id
      AND challenges.status = 'pending'
      AND d.status IN ('stopped', 'finished', 'failed');
  """,
)
