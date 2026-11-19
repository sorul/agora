"""Curated model catalog: the models a moderator may pick per debate.

Users never tune tokens or reasoning. Each `ModelProfile` carries the
safe word range of a model and the token budgets Agora derives from it:

- Speakers: `max_tokens` = `ceil(words * words_to_tokens * headroom)`
  (the settings factors) + `reasoning_headroom_tokens` (+ the metadata
  allowance of a turn that may carry corrections).
- Fact-checker: `fact_check_extraction_tokens` and
  `fact_check_verification_tokens` per batched call.

Why the Gemini numbers: with gemini-flash-latest (default reasoning) a
~300-word turn used 1218-1481 completion tokens against ~600 tokens of
visible text, and claim extraction used 1496 of its 1500 tokens, so the
JSON came back truncated. The profiles ask for `low` reasoning effort,
keep turns shorter (the word ranges below) and add a reasoning headroom
on top of the visible-text budget, bigger for the bigger models. Bigger
budgets mean bigger worst-case reservations in the metered client, so a
small debate budget pauses with `budget_exhausted` sooner.

Selection depends on the backend: `fake` offers only `fake/debate`;
`litellm` offers the curated Gemini profiles. A `default_model` the
backend does not offer is listed first with its catalog profile when it
has one (the profile the runtime applies), else a synthesized profile
with the pre-catalog limits, so existing setups keep working.

Temperature: curated profiles leave it unset, so the client applies
`AGORA_LLM_TEMPERATURE` (Gemini accepts it, reasoning or not).
"""

from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agora.billing.budget import max_tokens_for_words
from agora.config import Settings
from agora.llm.ports import ReasoningEffort

__all__ = [
  'CURATED_PROFILES',
  'FAKE_PROFILE',
  'ModelProfile',
  'available_profiles',
  'default_profile',
  'find_available',
  'intervention_max_tokens',
  'profile_for',
  'synthesized_profile',
]

PositiveInt = Annotated[int, Field(ge=1)]

# Limits before the catalog existed (and the `DebateConfig` bounds).
_LEGACY_MIN_WORDS = 20
_LEGACY_MAX_WORDS = 2000
_LEGACY_DEFAULT_WORDS = 300
_LEGACY_EXTRACTION_TOKENS = 1500
_LEGACY_VERIFICATION_TOKENS = 2000


class ModelProfile(BaseModel):
  """One selectable model and the limits Agora derives for it.

  `reasoning_effort` and `temperature` are sent with speaker requests
  only when set (`None` leaves the client default: no reasoning field,
  `AGORA_LLM_TEMPERATURE`). The fact-checker always uses temperature 0.
  """

  model_config = ConfigDict(frozen=True)

  id: str
  label: str
  reasoning_effort: ReasoningEffort | None = None
  temperature: Annotated[float, Field(ge=0, le=2)] | None = None
  min_words: PositiveInt
  max_words: PositiveInt
  default_words: PositiveInt
  reasoning_headroom_tokens: Annotated[int, Field(ge=0)] = 0
  fact_check_extraction_tokens: PositiveInt = _LEGACY_EXTRACTION_TOKENS
  fact_check_verification_tokens: PositiveInt = _LEGACY_VERIFICATION_TOKENS

  @model_validator(mode='after')
  def _check_words(self) -> Self:
    if not self.min_words <= self.default_words <= self.max_words:
      raise ValueError('default_words must lie within the word range')
    return self

  @property
  def reasoning(self) -> bool:
    return self.reasoning_effort is not None

  def allows_words(self, words: int) -> bool:
    return self.min_words <= words <= self.max_words


FAKE_PROFILE = ModelProfile(
  id='fake/debate',
  label='Simulado (sin coste)',
  min_words=_LEGACY_MIN_WORDS,
  max_words=_LEGACY_MAX_WORDS,
  default_words=_LEGACY_DEFAULT_WORDS,
)


def _gemini(
  name: str,
  label: str,
  *,
  max_words: int,
  default_words: int,
  headroom: int,
) -> ModelProfile:
  return ModelProfile(
    id=f'gemini/{name}',
    label=label,
    reasoning_effort='low',
    min_words=60,
    max_words=max_words,
    default_words=default_words,
    reasoning_headroom_tokens=headroom,
    fact_check_extraction_tokens=_LEGACY_EXTRACTION_TOKENS + headroom,
    fact_check_verification_tokens=_LEGACY_VERIFICATION_TOKENS + headroom,
  )


CURATED_PROFILES: tuple[ModelProfile, ...] = (
  _gemini(
    'gemini-flash-lite-latest',
    'Gemini Flash-Lite (económico)',
    max_words=350,
    default_words=180,
    headroom=1024,
  ),
  _gemini(
    'gemini-flash-latest',
    'Gemini Flash (recomendado)',
    max_words=400,
    default_words=200,
    headroom=1536,
  ),
  _gemini(
    'gemini-pro-latest',
    'Gemini Pro (máxima calidad)',
    max_words=500,
    default_words=250,
    headroom=2048,
  ),
)

_KNOWN = {p.id: p for p in (FAKE_PROFILE, *CURATED_PROFILES)}


def synthesized_profile(model_id: str) -> ModelProfile:
  """A profile with the pre-catalog limits for a model outside it."""
  return ModelProfile(
    id=model_id,
    label=model_id,
    min_words=_LEGACY_MIN_WORDS,
    max_words=_LEGACY_MAX_WORDS,
    default_words=_LEGACY_DEFAULT_WORDS,
  )


def profile_for(model_id: str) -> ModelProfile:
  """The catalog profile of `model_id`, else a synthesized one.

  Used at run time, where a stored debate keeps its model even when the
  backend no longer offers it.
  """
  return _KNOWN.get(model_id) or synthesized_profile(model_id)


def available_profiles(settings: Settings) -> tuple[ModelProfile, ...]:
  """Models a new debate may choose, the default one included."""
  offered = (
    CURATED_PROFILES if settings.llm_backend == 'litellm' else (FAKE_PROFILE,)
  )
  if any(p.id == settings.default_model for p in offered):
    return offered
  return (profile_for(settings.default_model), *offered)


def find_available(settings: Settings, model_id: str) -> ModelProfile | None:
  return next(
    (p for p in available_profiles(settings) if p.id == model_id), None
  )


def default_profile(settings: Settings) -> ModelProfile:
  """The profile of `settings.default_model` (always available)."""
  profile = find_available(settings, settings.default_model)
  assert profile is not None
  return profile


def intervention_max_tokens(
  profile: ModelProfile, words: int, words_to_tokens: Decimal
) -> int:
  """Speaker output budget before the metadata allowance.

  `words_to_tokens` already includes the settings headroom factor.
  """
  return (
    max_tokens_for_words(words, words_to_tokens)
    + profile.reasoning_headroom_tokens
  )
