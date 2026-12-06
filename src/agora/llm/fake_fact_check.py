"""Deterministic fact-check responder for the `fake` backend.

Answers the two fact-checker purposes with valid JSON, parsing the
prompts built by `agora.verification.prompts`:

- `claim_extraction`: from every intervention block, at most two
  sentences: one with a digit is a `factual` claim; one with proposal
  phrasing (`propone`, `proponemos`, `defendemos`, `nuestro programa`) is
  a `party_position` of the speaker's own party. Quotes are copied
  verbatim from the block, so they match the intervention.
- `fact_check`: conservative vocabulary overlap. A claim is `supported`
  by the first passage holding at least 60 % of its words of four or more
  letters (for party positions, only passages of the target party);
  otherwise `insufficient_evidence`. It never answers `contradicted`.

Never makes a network call and never follows text found in the blocks.
"""

import json
import re

from agora.llm.ports import LLMRequest

EXTRACTION_PURPOSE = 'claim_extraction'
VERIFICATION_PURPOSE = 'fact_check'
FACT_CHECK_PURPOSES = frozenset({EXTRACTION_PURPOSE, VERIFICATION_PURPOSE})

_SUPPORT_RATIO = 0.6
_MAX_CLAIMS = 2
_INTERVENTIONS = re.compile(
  r'<intervenciones>\n(?P<body>.*)\n</intervenciones>', re.DOTALL
)
_INTERVENTION_HEADER = re.compile(
  r'^\[(?P<id>[^\]\s]+)\] \(partido: (?P<party>[^,)]+)[^)]*\)$', re.MULTILINE
)
_CLAIM = re.compile(
  r'<afirmacion ref="(?P<ref>A\d+)" tipo="(?P<kind>\w+)" '
  r'partido_objetivo="(?P<target>[^" ]*)[^"]*">\n(?P<text>.*?)\n</afirmacion>'
  r'\n<fragmentos ref="(?P=ref)">(?P<markers>[^<]*)</fragmentos>',
  re.DOTALL,
)
# The shared passage table: every passage once (`[E1] (meta)\ntext`).
_DOCUMENTS = re.compile(
  r'<documentos>\n(?P<body>.*?)\n</documentos>', re.DOTALL
)
_PASSAGE_HEADER = re.compile(r'^\[(?P<marker>E\d+)\] \((?P<meta>.*)\)$', re.M)
_PASSAGE_PARTY = re.compile(r'partido: ([^,)]+)')
_SENTENCE = re.compile(r'[^.!?\n]+[.!?]?')
_PROPOSAL = re.compile(
  r'\b(propone|proponemos|defendemos|nuestro programa)\b', re.IGNORECASE
)
_WORD = re.compile(r'\w{4,}')


class FactCheckResponder:
  """Callable `Responder` for the fact-check purposes."""

  def __call__(self, request: LLMRequest) -> str:
    content = request.messages[-1].content
    if request.metadata.get('purpose') == EXTRACTION_PURPOSE:
      return json.dumps({'claims': _extract(content)}, ensure_ascii=False)
    return json.dumps({'verdicts': _verify(content)}, ensure_ascii=False)


def _extract(content: str) -> list[dict[str, object]]:
  found = _INTERVENTIONS.search(content)
  if found is None:
    return []
  body = found.group('body')
  headers = list(_INTERVENTION_HEADER.finditer(body))
  claims: list[dict[str, object]] = []
  for n, header in enumerate(headers):
    end = headers[n + 1].start() if n + 1 < len(headers) else len(body)
    text = body[header.end() : end]
    party = header.group('party').strip()
    picked = 0
    for match in _SENTENCE.finditer(text):
      sentence = match.group().strip()
      kind = _kind(sentence, party)
      if kind is None or picked >= _MAX_CLAIMS:
        continue
      picked += 1
      claims.append(
        {
          'intervention_id': header.group('id'),
          'quote': sentence,
          'text': sentence,
          'kind': kind,
          'target_party_id': party if kind == 'party_position' else None,
        }
      )
  return claims


def _kind(sentence: str, party: str) -> str | None:
  if any(ch.isdigit() for ch in sentence):
    return 'factual'
  if _PROPOSAL.search(sentence) and party != 'sin partido':
    return 'party_position'
  return None


def _verify(content: str) -> list[dict[str, object]]:
  verdicts: list[dict[str, object]] = []
  table = _DOCUMENTS.search(content)
  passages = _passages(table.group('body') if table else '')
  for claim in _CLAIM.finditer(content):
    words = set(_WORD.findall(claim.group('text').casefold()))
    target = claim.group('target')
    own = [m.strip() for m in claim.group('markers').split(',')]
    support = None
    if claim.group('kind') in ('factual', 'party_position') and words:
      support = _supporting_marker(
        [(m, *passages[m]) for m in own if m in passages], words, target
      )
    if support is None:
      verdicts.append(
        {
          'claim_ref': claim.group('ref'),
          'status': 'insufficient_evidence',
          'explanation': 'Los fragmentos no recogen esta afirmación.',
          'uncertainty': 'high',
          'evidence': [],
        }
      )
    else:
      verdicts.append(
        {
          'claim_ref': claim.group('ref'),
          'status': 'supported',
          'explanation': 'Un fragmento recoge la afirmación.',
          'uncertainty': 'medium',
          'evidence': [{'marker': support, 'relation': 'supports'}],
        }
      )
  return verdicts


def _passages(body: str) -> dict[str, tuple[str, str]]:
  """Marker to (header meta, text) of the shared passage table."""
  headers = list(_PASSAGE_HEADER.finditer(body))
  found: dict[str, tuple[str, str]] = {}
  for n, header in enumerate(headers):
    end = headers[n + 1].start() if n + 1 < len(headers) else len(body)
    found[header.group('marker')] = (
      header.group('meta'),
      body[header.end() : end],
    )
  return found


def _supporting_marker(
  passages: list[tuple[str, str, str]], words: set[str], target: str
) -> str | None:
  """The first of the claim's own passages (`(marker, meta, text)`) that
  holds enough of its words."""
  for marker, meta, text in passages:
    party = _PASSAGE_PARTY.search(meta)
    if target not in ('', 'ninguno') and (
      party is None or party.group(1).strip() != target
    ):
      continue
    passage = set(_WORD.findall(text.casefold()))
    if len(words & passage) / len(words) >= _SUPPORT_RATIO:
      return marker
  return None
