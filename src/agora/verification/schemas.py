"""Structured outputs of the fact-checker LLM calls, parsed from JSON.

Providers are not asked for native structured outputs: the reply text is
parsed as JSON (an optional Markdown ```json fence is tolerated) and
validated here. Anything else is an invalid output and fails the round.
`looks_truncated` recognizes JSON that stops mid-structure, so a reply
cut by the provider can be told apart from a malformed one.
"""

import json
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agora.verification.errors import VerificationFailedError
from agora.verification.models import (
  CLAIM_TEXT_MAX_CHARS,
  EXPLANATION_MAX_CHARS,
  ClaimKind,
  EvidenceRelation,
  Uncertainty,
  VerificationStatus,
)

MAX_EXTRACTED_CLAIMS = 60
"""Hard bound of one extraction reply; the service keeps fewer."""
MAX_VERDICT_EVIDENCE = 8

_FENCE = re.compile(r'^```(?:json)?\s*\n(?P<body>.*)\n```$', re.DOTALL)

ShortText = Annotated[
  str,
  Field(min_length=1, max_length=CLAIM_TEXT_MAX_CHARS),
]


class _Strict(BaseModel):
  model_config = ConfigDict(frozen=True, extra='ignore')


class ExtractedClaim(_Strict):
  intervention_id: Annotated[str, Field(min_length=1, max_length=200)]
  quote: ShortText
  text: ShortText
  kind: ClaimKind
  target_party_id: Annotated[str, Field(max_length=100)] | None = None


class ExtractionOutput(_Strict):
  claims: Annotated[
    tuple[ExtractedClaim, ...], Field(max_length=MAX_EXTRACTED_CLAIMS)
  ]


class VerdictEvidence(_Strict):
  marker: Annotated[str, Field(min_length=1, max_length=20)]
  relation: EvidenceRelation


class VerifierVerdict(_Strict):
  claim_ref: Annotated[str, Field(min_length=1, max_length=20)]
  status: VerificationStatus
  explanation: Annotated[str, Field(max_length=EXPLANATION_MAX_CHARS)]
  uncertainty: Uncertainty
  evidence: Annotated[
    tuple[VerdictEvidence, ...], Field(max_length=MAX_VERDICT_EVIDENCE)
  ] = ()


class VerificationOutput(_Strict):
  verdicts: Annotated[
    tuple[VerifierVerdict, ...], Field(max_length=MAX_EXTRACTED_CLAIMS)
  ]


def parse_output[T: BaseModel](content: str, schema: type[T], stage: str) -> T:
  """`content` as `schema`; raises `VerificationFailedError` otherwise."""
  text = content.strip()
  fenced = _FENCE.match(text)
  if fenced is not None:
    text = fenced.group('body').strip()
  try:
    return schema.model_validate(json.loads(text))
  except (ValueError, ValidationError) as error:
    raise VerificationFailedError(f'invalid_output: {stage}') from error


def looks_truncated(content: str) -> bool:
  """Whether `content` is JSON cut mid-structure: it opens an object or
  array (optionally after a Markdown fence) and ends inside a string or
  with brackets still open."""
  text = content.strip()
  if text.startswith('```'):
    text = text.split('\n', 1)[1] if '\n' in text else ''
    text = text.removesuffix('```').strip()
  if not text.startswith(('{', '[')):
    return False
  depth = 0
  in_string = escaped = False
  for char in text:
    if in_string:
      if escaped:
        escaped = False
      elif char == '\\':
        escaped = True
      elif char == '"':
        in_string = False
    elif char == '"':
      in_string = True
    elif char in '{[':
      depth += 1
    elif char in '}]':
      depth -= 1
  return in_string or depth > 0
