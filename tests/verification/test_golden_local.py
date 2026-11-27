"""Local-only debates keep their exact speaker and fact-check prompts."""

from tests.verification.conftest import Env
from tests.verification.golden_local import (
  GOLDEN_DIGEST,
  SPEAKER_DIGEST,
  local_digest,
  speaker_digest,
)


async def test_local_fact_check_prompts_and_verdicts_are_unchanged(
  env: Env,
) -> None:
  assert await local_digest(env) == GOLDEN_DIGEST


def test_local_speaker_prompts_are_unchanged() -> None:
  assert speaker_digest() == SPEAKER_DIGEST
