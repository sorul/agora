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
)
