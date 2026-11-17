"""Application settings loaded from the environment and `.env`."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
LLMBackend = Literal['fake', 'litellm']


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

  # LLM. `fake` needs no keys or network; `litellm` reads provider keys
  # (e.g. OPENAI_API_KEY) from the environment itself.
  llm_backend: LLMBackend = 'fake'
  default_model: str = 'fake/debate'
  llm_timeout_seconds: Annotated[float, Field(gt=0)] = 60.0
  llm_temperature: Annotated[float, Field(ge=0, le=2)] | None = 0.7
  fake_stream_delay_seconds: Annotated[float, Field(ge=0)] = 0.0

  # Billing. The USD->EUR rate is an approximate, manually maintained value;
  # override it with AGORA_USD_TO_EUR_RATE.
  usd_to_eur_rate: Annotated[Decimal, Field(gt=0)] = Decimal('0.92')
  fake_price_usd_per_1k_tokens: Annotated[Decimal, Field(ge=0)] = Decimal('0')
  # Average tokens per Spanish word; turns word limits into `max_tokens`.
  words_to_tokens_factor: Annotated[Decimal, Field(gt=0)] = Decimal('1.6')
  # Extra `max_tokens` over the word limit, so the provider rarely cuts a
  # word in half; the streaming word limiter enforces the exact limit.
  max_tokens_headroom_factor: Annotated[Decimal, Field(ge=1)] = Decimal('1.25')
  # Model id -> (input, output) USD per 1k tokens, as JSON in the env var.
  price_overrides_usd_per_1k_tokens: dict[str, tuple[Decimal, Decimal]] = {}

  @property
  def database_path(self) -> Path:
    """Application database (debates, interventions)."""
    return self.data_dir / 'agora.db'

  @property
  def checkpoints_path(self) -> Path:
    """LangGraph checkpoint database, kept apart from app data on purpose."""
    return self.data_dir / 'checkpoints.db'


@lru_cache
def get_settings() -> Settings:
  """Return the process-wide settings instance."""
  return Settings()
