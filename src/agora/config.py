"""Application settings loaded from the environment and `.env`."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
LLMBackend = Literal['fake', 'litellm']
# Only local embedders exist; `hashing` is a deterministic dev/test backend.
EmbeddingBackend = Literal['sentence_transformers', 'hashing']
# `none` disables web search; real providers are added once authorized.
SearchProviderName = Literal['none', 'fake', 'perplexity']


class Settings(BaseSettings):
  """Runtime configuration. Every field maps to an `AGORA_*` variable."""

  model_config = SettingsConfigDict(
    env_prefix='AGORA_',
    env_file='.env',
    env_file_encoding='utf-8',
    extra='ignore',
  )

  data_dir: Path = Path('data')
  log_level: LogLevel = 'INFO'
  # Structured logs (see `agora.observability`). `None` uses
  # `<data_dir>/logs`. The file rotates at `log_max_bytes`, keeping
  # `log_backup_count` backups (at least one, or it would grow forever).
  log_dir: Path | None = None
  log_max_bytes: Annotated[int, Field(ge=1024)] = 10 * 1024 * 1024
  log_backup_count: Annotated[int, Field(ge=1, le=100)] = 5
  log_json_console: bool = False
  # Off: prompts, passages and interventions are logged as length + hash.
  log_content: bool = False
  # Records waiting for the writer thread; a full queue drops new ones.
  log_queue_size: Annotated[int, Field(ge=1)] = 10_000

  # LLM. `fake` needs no keys or network; `litellm` reads provider keys
  # (e.g. OPENAI_API_KEY) from the environment itself.
  llm_backend: LLMBackend = 'fake'
  default_model: str = 'fake/debate'
  llm_timeout_seconds: Annotated[float, Field(gt=0)] = 60.0
  llm_temperature: Annotated[float, Field(ge=0, le=2)] | None = 0.7
  fake_stream_delay_seconds: Annotated[float, Field(ge=0)] = 0.0
  # Model of the independent fact-checker; `None` uses `default_model`.
  fact_check_model: str | None = None
  # Models of the system roles (Phase 5); `None` uses the debate's model.
  # Resolved with `agora.llm.catalog.resolve_role_model`.
  coordinator_model: str | None = None
  summary_model: str | None = None
  # Claim extractor of the fact-checker; `None` uses the fact-check model.
  claim_extraction_model: str | None = None
  # Direct challenges (Phase 5): a pending challenge expires when this
  # many rounds started after the one it was made in; the coordinator
  # stops prioritizing challenge answers between the same two parties
  # after this many consecutive ones (anti-loop).
  challenge_expiry_rounds: Annotated[int, Field(ge=1, le=50)] = 2
  max_pair_exchanges: Annotated[int, Field(ge=1, le=50)] = 2
  # Hybrid coordinator (Phase 5): on a real balance tie only, the
  # coordinator model may pick the next speaker (see
  # `orchestration.hybrid_coordinator`); any failure keeps the
  # deterministic choice. At most this many calls per round.
  hybrid_coordination_enabled: bool = True
  coordinator_timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 8.0
  coordinator_max_calls_per_round: Annotated[int, Field(ge=0, le=50)] = 2
  # Hybrid memory (Phase 5): the summarizer runs once this many party
  # turns left a debate's recent window since its last summary version;
  # a summary's rendered prompt section is at most `max_chars` (also the
  # budget of the transcript excerpts used as fallback).
  memory_summary_batch: Annotated[int, Field(ge=1, le=50)] = 4
  memory_summary_max_chars: Annotated[int, Field(ge=200, le=20000)] = 2000
  memory_summary_timeout_seconds: Annotated[float, Field(gt=0, le=300)] = 20.0
  # Parallel openings (Phase 5): at most this many opening statements
  # stream at once when a debate's `parallel_openings` is on.
  max_parallel_llm_calls: Annotated[int, Field(ge=1, le=16)] = 3
  # Repetition detection (Phase 5, `orchestration.repetition`): flags a
  # turn whose word 3-gram Jaccard or local embedding cosine with an
  # earlier one reaches these thresholds. e5 cosines are compressed:
  # measured offline with multilingual-e5-small on Spanish pairs,
  # paraphrases scored 0.967-0.977 and different arguments on the same
  # topic 0.876-0.908, hence 0.94.
  repetition_detection_enabled: bool = True
  repetition_similarity_threshold: Annotated[float, Field(ge=0, le=1)] = 0.94
  repetition_ngram_threshold: Annotated[float, Field(gt=0, le=1)] = 0.5
  # Wall-clock limit of one round verification (every call included); a
  # verification that exceeds it fails with error `timeout`.
  fact_check_timeout_seconds: Annotated[float, Field(gt=0)] = 120.0

  # Billing. The USD->EUR rate is an approximate, manually maintained value;
  # override it with AGORA_USD_TO_EUR_RATE.
  usd_to_eur_rate: Annotated[Decimal, Field(gt=0)] = Decimal('0.92')
  fake_price_usd_per_1k_tokens: Annotated[Decimal, Field(ge=0)] = Decimal('0')
  # Average tokens per Spanish word; turns word limits into `max_tokens`.
  words_to_tokens_factor: Annotated[Decimal, Field(gt=0)] = Decimal('1.6')
  # Extra `max_tokens` over the word limit, so the provider rarely cuts a
  # word in half; the streaming word limiter enforces the exact limit.
  max_tokens_headroom_factor: Annotated[Decimal, Field(ge=1)] = Decimal('1.25')
  # Highest limit a moderator may set with `set_budget` (EUR): a guard
  # against a typo turning into an unbounded spend.
  max_budget_eur: Annotated[Decimal, Field(gt=0)] = Decimal('100')
  # Model id -> (input, output) USD per 1k tokens, as JSON in the env var.
  price_overrides_usd_per_1k_tokens: dict[str, tuple[Decimal, Decimal]] = {}

  # Embeddings. Inference is always local; the model is fetched from the
  # Hugging Face hub into `models_dir` once unless `local_files_only`.
  embedding_backend: EmbeddingBackend = 'sentence_transformers'
  embedding_model: str = 'intfloat/multilingual-e5-small'
  embedding_local_files_only: bool = False
  embedding_device: str = 'cpu'
  embedding_batch_size: Annotated[int, Field(ge=1, le=512)] = 32
  hashing_embedding_dimension: Annotated[int, Field(ge=8, le=4096)] = 256

  # Ingestion and retrieval.
  max_upload_bytes: Annotated[int, Field(ge=1)] = 20 * 1024 * 1024
  chunk_size: Annotated[int, Field(ge=100, le=8000)] = 1000
  chunk_overlap: Annotated[int, Field(ge=0)] = 150
  retrieval_top_k: Annotated[int, Field(ge=1, le=50)] = 6
  # Cosine floor calibrated for multilingual-e5-small (Spanish): relevant
  # query-passage pairs score ~0.84-0.87, on-topic but wrong passages
  # ~0.78-0.80 and unrelated text ~0.76, since E5 scores are compressed
  # into a high band. The value is model-specific: recalibrate it whenever
  # AGORA_EMBEDDING_MODEL changes (the hashing dev backend needs ~0.05).
  retrieval_min_score: Annotated[float, Field(ge=-1, le=1)] = 0.82
  retrieval_max_context_chars: Annotated[int, Field(ge=1)] = 4000
  # Share of `retrieval_top_k` reserved for the speaking party's own
  # documents in documentary turns (rounded up); 0 disables the quota.
  # Measured on the local index (e5-small, «vivienda»): a party's best
  # chunks score ~0.85-0.88, so `retrieval_min_score` applies unchanged.
  retrieval_own_party_share: Annotated[float, Field(ge=0, le=1)] = 0.5
  # Hybrid ranking (Phase 6.1, `RetrievalService`): each search fetches
  # this many times the passages it needs from the dense index, drops
  # tables of contents and reorders the pool by the dense score plus
  # `retrieval_lexical_weight` times a pool-normalized BM25 score. The
  # admission floor stays `retrieval_min_score` on the dense score. A
  # multiplier of 1 with weight 0 and no TOC filter is the dense ranking.
  retrieval_candidate_multiplier: Annotated[int, Field(ge=1, le=10)] = 4
  retrieval_lexical_weight: Annotated[float, Field(ge=0, le=1)] = 0.02
  retrieval_filter_toc: bool = True

  # External web search (Phase 6, `agora.search`). The provider is the
  # global capability: `none` builds no search adapter at all (only the
  # disabled one, which refuses every request), `fake` the deterministic
  # fake provider for tests and local demos, `perplexity` the Perplexity
  # Search API (real, paid requests; needs `search_api_key`). Each debate
  # still opts in with `DebateConfig.web_search_enabled`. The key is read
  # from `.env` only and never logged nor returned by the API.
  search_provider: SearchProviderName = 'none'
  search_api_key: SecretStr | None = None
  # Launched searches per debate, and per intervention or claim.
  search_max_per_debate: Annotated[int, Field(ge=0, le=200)] = 10
  search_max_per_intervention: Annotated[int, Field(ge=0, le=20)] = 2
  search_max_results: Annotated[int, Field(ge=1, le=20)] = 5
  search_max_excerpt_chars: Annotated[int, Field(ge=100, le=4000)] = 800
  # Only this bounded query string is sent to a provider.
  search_max_query_chars: Annotated[int, Field(ge=20, le=500)] = 200
  search_timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 10.0
  # Retries of retryable failures (timeouts, rate limits, 5xx), with an
  # exponential backoff starting at `search_retry_backoff_seconds`.
  search_max_retries: Annotated[int, Field(ge=0, le=5)] = 2
  search_retry_backoff_seconds: Annotated[float, Field(ge=0, le=30)] = 0.5
  # Fixed fake price per request (USD), reserved on the debate budget.
  search_fake_price_usd_per_request: Annotated[Decimal, Field(ge=0)] = Decimal(
    '0.005'
  )

  @model_validator(mode='after')
  def _check_knowledge(self) -> Self:
    if self.chunk_overlap >= self.chunk_size:
      raise ValueError('chunk_overlap must be smaller than chunk_size')
    if self.retrieval_max_context_chars < self.chunk_size:
      # Otherwise a single full chunk could never fit the context budget.
      raise ValueError(
        'retrieval_max_context_chars must be at least chunk_size'
      )
    if self.search_provider == 'perplexity' and self.search_api_key is None:
      raise ValueError(
        'AGORA_SEARCH_API_KEY is required by the perplexity search provider'
      )
    return self

  @property
  def resolved_fact_check_model(self) -> str:
    """The fact-checker model, falling back to `default_model`."""
    return self.fact_check_model or self.default_model

  @property
  def resolved_log_dir(self) -> Path:
    """Directory of the rotated JSON-lines log file."""
    return self.log_dir if self.log_dir is not None else self.data_dir / 'logs'

  @property
  def database_path(self) -> Path:
    """Application database (debates, interventions)."""
    return self.data_dir / 'agora.db'

  @property
  def checkpoints_path(self) -> Path:
    """LangGraph checkpoint database, kept apart from app data on purpose."""
    return self.data_dir / 'checkpoints.db'

  @property
  def models_dir(self) -> Path:
    """Local cache of downloaded embedding models."""
    return self.data_dir / 'models'

  @property
  def qdrant_path(self) -> Path:
    """Qdrant local-mode storage (locked by one process at a time)."""
    return self.data_dir / 'qdrant'

  @property
  def documents_dir(self) -> Path:
    """Read-only managed copies of ingested documents."""
    return self.data_dir / 'documents'


@lru_cache
def get_settings() -> Settings:
  """Return the process-wide settings instance."""
  return Settings()
