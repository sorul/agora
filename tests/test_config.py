from decimal import Decimal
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


def test_billing_defaults() -> None:
  settings = Settings(_env_file=None)

  assert settings.usd_to_eur_rate == Decimal('0.92')
  assert settings.fake_price_usd_per_1k_tokens == Decimal('0')
  assert settings.words_to_tokens_factor == Decimal('1.6')
  assert settings.price_overrides_usd_per_1k_tokens == {}


def test_price_overrides_from_environment(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv(
    'AGORA_PRICE_OVERRIDES_USD_PER_1K_TOKENS',
    '{"openai/x": ["0.001", "0.002"]}',
  )

  settings = Settings(_env_file=None)

  assert settings.price_overrides_usd_per_1k_tokens == {
    'openai/x': (Decimal('0.001'), Decimal('0.002'))
  }


def test_knowledge_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.delenv('AGORA_DATA_DIR', raising=False)

  settings = Settings(_env_file=None)

  assert settings.embedding_model == 'intfloat/multilingual-e5-small'
  assert settings.embedding_backend == 'sentence_transformers'
  assert settings.embedding_local_files_only is False
  assert settings.embedding_device == 'cpu'
  assert settings.embedding_batch_size == 32
  assert settings.chunk_size == 1000
  assert settings.chunk_overlap == 150
  assert settings.retrieval_top_k == 6
  assert settings.retrieval_min_score == 0.82
  assert settings.retrieval_max_context_chars == 4000
  assert settings.max_upload_bytes == 20 * 1024 * 1024


def test_knowledge_paths_live_under_data_dir(tmp_path: Path) -> None:
  settings = Settings(_env_file=None, data_dir=tmp_path)

  assert settings.models_dir == tmp_path / 'models'
  assert settings.qdrant_path == tmp_path / 'qdrant'
  assert settings.documents_dir == tmp_path / 'documents'


def test_chunk_overlap_must_be_smaller_than_size() -> None:
  with pytest.raises(ValueError, match='chunk_overlap'):
    Settings(_env_file=None, chunk_size=200, chunk_overlap=200)


def test_unknown_embedding_backend_is_rejected() -> None:
  with pytest.raises(ValueError):
    Settings(_env_file=None, embedding_backend='openai')  # type: ignore[arg-type]


def test_web_search_capability_is_off_by_default() -> None:
  settings = Settings(_env_file=None)

  assert settings.search_provider == 'none'
  assert settings.search_api_key is None
  assert 'web_search_enabled' not in Settings.model_fields


def test_search_provider_accepts_only_known_values(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv('AGORA_SEARCH_PROVIDER', 'fake')
  assert Settings(_env_file=None).search_provider == 'fake'
  with pytest.raises(ValueError):
    Settings(_env_file=None, search_provider='perplexity')  # type: ignore[arg-type]


def test_search_limits_have_safe_bounds() -> None:
  settings = Settings(_env_file=None)

  assert settings.search_max_per_debate == 10
  assert settings.search_max_per_intervention == 2
  assert settings.search_max_results == 5
  with pytest.raises(ValueError):
    Settings(_env_file=None, search_max_results=50)
  with pytest.raises(ValueError):
    Settings(_env_file=None, search_timeout_seconds=0)


def test_search_api_key_is_never_exposed(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setenv('AGORA_SEARCH_API_KEY', 'pplx-super-secreta')
  settings = Settings(_env_file=None)

  assert settings.search_api_key is not None
  assert settings.search_api_key.get_secret_value() == 'pplx-super-secreta'
  for text in (repr(settings), str(settings), settings.model_dump_json()):
    assert 'pplx-super-secreta' not in text


def test_context_budget_must_fit_one_chunk() -> None:
  with pytest.raises(ValueError, match='retrieval_max_context_chars'):
    Settings(_env_file=None, chunk_size=1000, retrieval_max_context_chars=500)
