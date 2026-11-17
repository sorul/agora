from pathlib import Path

import pytest

from agora.config import Settings, get_settings


def test_defaults_point_to_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.delenv('AGORA_DATA_DIR', raising=False)
  monkeypatch.delenv('AGORA_LOG_LEVEL', raising=False)

  settings = Settings(_env_file=None)

  assert settings.data_dir == Path('data')
  assert settings.log_level == 'INFO'
  assert settings.database_path == Path('data') / 'agora.db'
  assert settings.checkpoints_path == Path('data') / 'checkpoints.db'


def test_environment_overrides_defaults(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  monkeypatch.setenv('AGORA_DATA_DIR', str(tmp_path))
  monkeypatch.setenv('AGORA_LOG_LEVEL', 'DEBUG')

  settings = Settings(_env_file=None)

  assert settings.data_dir == tmp_path
  assert settings.log_level == 'DEBUG'
  assert settings.database_path == tmp_path / 'agora.db'


def test_app_and_checkpoint_databases_are_separate_files() -> None:
  settings = Settings(_env_file=None)

  assert settings.database_path != settings.checkpoints_path


def test_get_settings_returns_settings_instance() -> None:
  assert isinstance(get_settings(), Settings)
