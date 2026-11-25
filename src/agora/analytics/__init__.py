"""Read-only usage, cost, retrieval and coordination analytics.

Every figure is computed from persisted records (the cost ledger, rounds,
retrieval logs, repetition flags, memory summaries and the diagnostic
trace); nothing here calls an LLM or writes. See `service`.
"""
