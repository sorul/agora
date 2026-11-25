import pytest

from agora.config import Settings
from agora.debate.models import DebateConfig
from agora.settings_store.registry import (
  REGISTRY,
  SettingGroup,
  define,
)

SECRET_WORDS = ('key', 'secret', 'token', 'password', 'credential')


@pytest.mark.parametrize(
  'key', ['openai_api_key', 'search_secret', 'auth_token', 'db_password']
)
def test_refuses_secret_like_keys(key: str) -> None:
  with pytest.raises(ValueError, match='secret-like'):
    define(key, SettingGroup.APPLICATION, 'models', 'Etiqueta', 'Texto.')


def test_every_entry_is_a_known_non_secret_field() -> None:
  for definition in REGISTRY.values():
    owner = (
      Settings if definition.group is SettingGroup.APPLICATION else DebateConfig
    )
    assert definition.key in owner.model_fields
    assert not any(word in definition.key for word in SECRET_WORDS)
    assert definition.label and definition.description


def test_never_registers_paths_or_backends() -> None:
  assert not {
    'data_dir',
    'log_dir',
    'llm_backend',
    'embedding_backend',
    'web_search_enabled',
    'price_overrides_usd_per_1k_tokens',
  } & set(REGISTRY)
