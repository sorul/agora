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
)
