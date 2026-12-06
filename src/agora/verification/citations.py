"""The passages a speaker cited for one claim (evidence integrity, §8).

An intervention stores its valid local citations in first-appearance
order of their markers (`orchestration.grounding.validate_citations`):
the n-th distinct valid `[Fk]` of the text is `citations[n]`; markers
in `invalid_citation_markers` have no citation. The markers of a claim
are those of the sentence(s) its quote spans, plus the marker groups
right after that sentence (`… garantizada. [F2]`).

When the marker count does not match the stored citations (rows written
by older code, or a parsing difference), nothing is resolved rather
than guessing: the claim keeps its ordinary retrieval.
"""

import re
from collections.abc import Sequence

from agora.debate.models import Intervention
from agora.knowledge.models import Citation

_GROUPS = (
  # Web search debates parse mixed groups (`[F1, W2]`); the others only
  # `[F1, F2]` groups, exactly like the speaker's validation.
  re.compile(r'\[\s*([FW]\d+(?:\s*[,;]\s*[FW]\d+)*)\s*\]'),
  re.compile(r'\[\s*(F\d+(?:\s*[,;]\s*F\d+)*)\s*\]'),
)
_ONE = re.compile(r'([FW])(\d+)')
_SENTENCE_END = re.compile(r'[.!?\n]')
_TRAILING_GROUP = re.compile(r'\s*\[[^\[\]\n]{1,40}\]')


def marker_citations(intervention: Intervention) -> dict[str, Citation]:
  """`F<n>` marker of the intervention's text to its stored citation;
  empty when the markers cannot be matched unambiguously."""
  citations = intervention.citations
  if not citations:
    return {}
  invalid = set(intervention.invalid_citation_markers)
  for group in _GROUPS:
    order: list[str] = []
    for marker in _markers(group, intervention.content):
      valid = marker.startswith('F') and f'[{marker}]' not in invalid
      if valid and marker not in order:
        order.append(marker)
    if len(order) == len(citations):
      return dict(zip(order, citations, strict=True))
  return {}


def claim_markers(content: str, start: int, end: int) -> list[str]:
  """Distinct `F<n>` markers of the sentences spanning `content[start:
  end]`, in order of appearance."""
  begin = 0
  for match in _SENTENCE_END.finditer(content, 0, start):
    begin = match.end()
  stop = len(content)
  found = _SENTENCE_END.search(content, end)
  if found is not None:
    stop = found.end()
    while trailing := _TRAILING_GROUP.match(content, stop):
      stop = trailing.end()
  span = content[begin:stop]
  markers: list[str] = []
  for marker in _markers(_GROUPS[0], span):
    if marker.startswith('F') and marker not in markers:
      markers.append(marker)
  return markers


def cited_for_claim(
  intervention: Intervention, quote: str
) -> tuple[Citation, ...]:
  """The citations the speaker attached to the sentence of `quote` (an
  exact substring of the intervention's content)."""
  start = intervention.content.find(quote)
  if start < 0 or not quote:
    return ()
  by_marker = marker_citations(intervention)
  if not by_marker:
    return ()
  chosen: list[Citation] = []
  for marker in claim_markers(intervention.content, start, start + len(quote)):
    found = by_marker.get(marker)
    if found is not None and found not in chosen:
      chosen.append(found)
  return tuple(chosen)


def _markers(group: re.Pattern[str], text: str) -> Sequence[str]:
  return [
    f'{letter}{int(number)}'
    for match in group.finditer(text)
    for letter, number in _ONE.findall(match.group(1))
  ]
