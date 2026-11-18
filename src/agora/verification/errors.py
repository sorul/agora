"""Errors raised by the verification feature, independent of adapters."""


class VerificationFailedError(RuntimeError):
  """A round could not be verified (LLM error, invalid JSON or schema).

  No verdict is invented: the round is recorded as `failed`. The message
  is safe to persist and show; it never holds prompt or passage text.
  """
