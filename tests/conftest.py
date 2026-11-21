import ipaddress
import os
import socket
from collections.abc import Iterator
from typing import Any

import pytest

from agora.knowledge.embeddings import sentence_transformer

# Never let litellm fetch its remote price map during tests.
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'

# Opt-in for the gated real-model tests, which may download the model.
MODEL_TESTS_ENABLED = os.environ.get('AGORA_RUN_MODEL_TESTS') == '1'


class ExternalCallError(AssertionError):
  """A default test run tried to reach the network or load a real model."""


def _is_loopback(address: Any) -> bool:
  if not isinstance(address, tuple) or not address:
    return True  # AF_UNIX paths and other local families.
  host = str(address[0])
  if host == 'localhost':
    return True
  try:
    return ipaddress.ip_address(host).is_loopback
  except ValueError:
    return False


def _refuse_model_load(name: str, **kwargs: Any) -> Any:
  raise ExternalCallError(
    f'test tried to load the real embedding model {name!r}; '
    'set AGORA_RUN_MODEL_TESTS=1 for the gated model tests'
  )


@pytest.fixture(autouse=True)
def _no_external_calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
  """Default runs are offline: only loopback sockets, no real model."""
  if MODEL_TESTS_ENABLED:
    yield
    return
  real_connect = socket.socket.connect
  real_connect_ex = socket.socket.connect_ex

  def connect(self: socket.socket, address: Any) -> None:
    if not _is_loopback(address):
      raise ExternalCallError(f'test tried to connect to {address!r}')
    real_connect(self, address)

  def connect_ex(self: socket.socket, address: Any) -> int:
    if not _is_loopback(address):
      raise ExternalCallError(f'test tried to connect to {address!r}')
    return real_connect_ex(self, address)

  monkeypatch.setattr(socket.socket, 'connect', connect)
  monkeypatch.setattr(socket.socket, 'connect_ex', connect_ex)
  monkeypatch.setattr(
    sentence_transformer, '_load_sentence_transformer', _refuse_model_load
  )
  yield


@pytest.fixture(autouse=True)
def _stop_debates_after_their_rounds(monkeypatch: pytest.MonkeyPatch) -> None:
  from tests.api.helpers import install_round_stop

  install_round_stop(monkeypatch)
