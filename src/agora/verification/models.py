"""Verification domain models."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from agora.knowledge.models import Citation
from agora.shared.types import NonEmptyStr


class ClaimStatus(StrEnum):
  """Outcome of checking a claim against the evidence corpus.

  Absence of evidence yields `UNVERIFIABLE`, never `REFUTED`: a claim is
  refuted only when cited evidence contradicts it.
  """

  VERIFIED = 'verified'
  REFUTED = 'refuted'
  UNVERIFIABLE = 'unverifiable'


class Claim(BaseModel):
  """A factual claim extracted from an intervention."""

  model_config = ConfigDict(frozen=True)

  id: NonEmptyStr
  intervention_id: NonEmptyStr
  text: NonEmptyStr
  status: ClaimStatus
  citations: tuple[Citation, ...] = ()
  rationale: str
