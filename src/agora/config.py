"""Application settings loaded from the environment and `.env`."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']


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
