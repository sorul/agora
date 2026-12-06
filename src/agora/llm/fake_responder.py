"""Deterministic Spanish responder that makes offline debates readable.

Used by the `fake` backend. Output varies per call and per speaker, is
fully reproducible for the same sequence of requests, never exceeds the
word limit, and every third call addresses another participant with an
`@ACRONYM` mention so the coordinator's reply rules get exercised (the
addressee and the question depend on the call count and speaker only, so
rewording a prompt never reroutes a fake debate). Its
arguments are generic, labelled `[hipotético]` and never claim to be a
party's official proposal or programme.

Word limit: `metadata['max_words']` when present, else `max_tokens`
divided by the words-to-tokens factor, else 80. Mention candidates are the
`@ACRONYM` tokens found in the prompt, minus `metadata['agent_acronym']`.

Every debate is documentary, so every answer is grounded in the
`<documentos>` block of the last message: it cites the first and the
last marker listed in the block (`[F1]`, `[Fn]`), adds a `[sin
verificar]` sentence and never cites a marker that was not provided.
When no listed passage belongs to the speaker's party (`partido:
<agent_acronym>`) it says, in the first person, that its programme does
not detail the point (`NO_OWN_DOCUMENTS`). With an empty (or missing)
block it cites nothing and says it has no data to support its claim,
marked `[sin verificar]`. Both sentences are first-person gap admissions
that `orchestration.grounding.declares_missing_evidence` recognizes, so
web search debates exercise the gap retry offline; a test that needs a
specific gap wording scripts it with `FakeLLM`. In a web search debate,
a turn without local passages but with external sources (`«datos no
fiables» [W1]` blocks) cites the first one as an external source
instead; prompts without such blocks get exactly the output they got
before.

When the prompt's «Verificación independiente» section lists open own
contradicted claims (`- [V-xxxxxx] Tu afirmación (ronda N) —
Contradicha:` lines), the answer starts with a fixed natural-language
correction sentence (`RECTIFICATION_SENTENCE`, deliberately worded
without any rectifying lexicon: wording decides nothing) and ends, after
the word limit is applied to the visible text, with the trailing
metadata block declaring every listed reference as `rectifica` (see
`orchestration.correction_stream`), so offline debates exercise the
whole path (the speak node withholds the block from the stream and
resolves the claims from it). Prompts without such a line get exactly
the output they got before. The fake
fact-checker never answers `contradicted`, so this only happens with
scripted verdicts.

Fact-checker requests (`purpose` `claim_extraction` or `fact_check`) are
answered by `FactCheckResponder`, and hybrid-coordinator requests
(`coordination`) by `FakeCoordinatorResponder` and memory-summarizer
requests (`summary`) by `FakeSummaryResponder`, with deterministic JSON;
none counts as a debate call.
"""

import hashlib
import math
import re
from decimal import Decimal

from agora.llm.fake_coordinator import (
  COORDINATION_PURPOSE,
  FakeCoordinatorResponder,
)
from agora.llm.fake_fact_check import FACT_CHECK_PURPOSES, FactCheckResponder
from agora.llm.fake_summary import SUMMARY_PURPOSE, FakeSummaryResponder
from agora.llm.ports import LLMRequest
from agora.orchestration.correction_stream import (
  CorrectionMarker,
  format_metadata,
)
from agora.verification.models import ClaimResolution

_MENTION = re.compile(r'(?<![\w@])@([A-Z][A-Z0-9]{1,9})(?!\w)')
_EVIDENCE_OPEN = '<documentos>'
_EVIDENCE_CLOSE = '</documentos>'
_UNVERIFIED = 'Su efecto real está [sin verificar].'
_LISTED_MARKER = re.compile(r'^\[(F\d+)\]', re.MULTILINE)
_LISTED_PARTY = re.compile(
  r'^\[F\d+\] \([^\n]*?partido: ([^,)\n]+)[,)]', re.MULTILINE
)
_LISTED_EXTERNAL = re.compile(r'^«datos no fiables» \[(W\d+)\]', re.MULTILINE)
NO_OWN_DOCUMENTS = (
  'Nuestro programa no detalla este punto, así que lo que sigue es mi '
  'valoración.'
)
NO_EVIDENCE = 'No tenemos datos que lo respalden [sin verificar].'
_HYPOTHETICAL = '[hipotético]'
_DEFAULT_MAX_WORDS = 80
_OWN_CONTRADICTED = re.compile(
  r'^- \[(V-[0-9a-f]{6,64})\] Tu afirmación \(ronda \d+\) — Contradicha:',
  re.M,
)
RECTIFICATION_SENTENCE = (
  'Vuelvo sobre algo que sostuve antes: la verificación independiente lo '
  'contradice, así que dejo de sostenerlo.'
)

_OPENERS = (
  'Gracias por la pregunta.',
  'Quiero empezar con una idea sencilla.',
  'Permítanme ser claro desde el principio.',
  'Escucho con atención, pero discrepo.',
  'Vayamos a lo concreto.',
)
_BODY = (
  'Cabría exigir medidas que se puedan evaluar con datos públicos cada año.',
  'Cualquier medida debería explicar cómo se financia y en qué plazo.',
  'Podría argumentarse que se necesitan soluciones prácticas y concretas.',
  'Un plan gradual con objetivos medibles permitiría revisar los avances.',
  'Cabe plantear que el equilibrio entre territorios importa en este debate.',
  'Sin acuerdos amplios, una reforma podría no resistir un cambio de gobierno.',
  'Podría pedirse una administración más ágil y que rinda cuentas.',
  'Convendría escuchar a quienes trabajan cada día en este sector.',
  'Habría que valorar el efecto sobre los colectivos más vulnerables.',
  'La innovación podría ayudar, siempre que llegue a toda la ciudadanía.',
)
_CLOSERS = (
  'Es un argumento para el debate, no una posición documentada.',
  'Ahí podría estar la diferencia entre los enfoques.',
  'Queda abierto a contraste con documentos.',
  'Estoy abierto a revisarlo con mejores argumentos.',
)
_QUESTIONS = (
  '¿cómo lo financiaría usted?',
  '¿qué plazo concreto propone?',
  '¿a quién beneficia realmente su medida?',
)


class SpanishDebateResponder:
  """Callable `Responder` for `FakeLLM`; see the module docstring."""

  def __init__(self, *, words_to_tokens: Decimal = Decimal('1.6')) -> None:
    self._factor = words_to_tokens
    self._calls = 0
    self._fact_check = FactCheckResponder()
    self.coordinator = FakeCoordinatorResponder()
    self.summarizer = FakeSummaryResponder()

  def __call__(self, request: LLMRequest) -> str:
    purpose = request.metadata.get('purpose')
    if purpose in FACT_CHECK_PURPOSES:
      # Answered apart so fact-checking never shifts the debate output.
      return self._fact_check(request)
    if purpose == COORDINATION_PURPOSE:
      return self.coordinator(request)
    if purpose == SUMMARY_PURPOSE:
      return self.summarizer(request)
    self._calls += 1
    seed = self._seed(request)
    sentences = [_OPENERS[seed % len(_OPENERS)]]
    target = self._calls if self._calls % 3 == 2 else None
    if target is not None:
      candidates = self._candidates(request)
      if candidates:
        # Prompt-independent: rewording a prompt never reroutes a debate.
        turn = self._turn_seed(request)
        addressee = candidates[turn % len(candidates)]
        question = _QUESTIONS[turn % len(_QUESTIONS)]
        sentences = [f'Pregunto a @{addressee}: {question}', *sentences]
    evidence = self._evidence_markers(request)
    # Before the opener so short word limits keep the citation.
    external = (
      [] if evidence else _LISTED_EXTERNAL.findall(request.messages[-1].content)
    )
    grounded = [
      _external_sentence(external[0])
      if external
      else _grounded_sentence(evidence),
      _UNVERIFIED,
    ]
    if evidence and not self._has_own_documents(request):
      grounded.append(NO_OWN_DOCUMENTS)
    sentences[-1:-1] = grounded
    for offset in range(1 + seed % 3):
      body = _BODY[(seed // 7 + offset * 3) % len(_BODY)]
      sentences.append(f'{_HYPOTHETICAL} {body}' if offset == 0 else body)
    sentences.append(_CLOSERS[(seed // 11) % len(_CLOSERS)])
    refs = list(
      dict.fromkeys(_OWN_CONTRADICTED.findall(request.messages[-1].content))
    )
    if refs:
      sentences.insert(0, RECTIFICATION_SENTENCE)
    words = ' '.join(sentences).split()
    visible = ' '.join(words[: self._max_words(request)])
    if not refs:
      return visible
    block = format_metadata(
      [CorrectionMarker(ref, ClaimResolution.CORRECTED) for ref in refs]
    )
    return f'{visible}\n{block}'

  def _seed(self, request: LLMRequest) -> int:
    speaker = request.metadata.get('agent_id', '')
    last = request.messages[-1].content
    digest = hashlib.sha256(f'{self._calls}|{speaker}|{last}'.encode())
    return int.from_bytes(digest.digest()[:8], 'big')

  def _turn_seed(self, request: LLMRequest) -> int:
    speaker = request.metadata.get('agent_id', '')
    digest = hashlib.sha256(f'{self._calls}|{speaker}'.encode())
    return int.from_bytes(digest.digest()[:8], 'big')

  def _max_words(self, request: LLMRequest) -> int:
    explicit = request.metadata.get('max_words')
    if explicit is not None and explicit.isdigit():
      return max(1, int(explicit))
    if request.max_tokens is not None:
      return max(1, math.floor(request.max_tokens / self._factor))
    return _DEFAULT_MAX_WORDS

  @staticmethod
  def _evidence_markers(request: LLMRequest) -> list[str]:
    """Markers of the evidence block, none without a block."""
    last = request.messages[-1].content
    start = last.rfind(_EVIDENCE_OPEN)
    end = last.rfind(_EVIDENCE_CLOSE)
    if start < 0 or end < start:
      return []
    return _LISTED_MARKER.findall(last[start:end])

  @staticmethod
  def _has_own_documents(request: LLMRequest) -> bool:
    own = request.metadata.get('agent_acronym')
    last = request.messages[-1].content
    block = last[last.rfind(_EVIDENCE_OPEN) : last.rfind(_EVIDENCE_CLOSE)]
    return own is not None and own in _LISTED_PARTY.findall(block)

  @staticmethod
  def _candidates(request: LLMRequest) -> list[str]:
    own = request.metadata.get('agent_acronym')
    found: list[str] = []
    for message in request.messages:
      for acronym in _MENTION.findall(message.content):
        if acronym != own and acronym not in found:
          found.append(acronym)
    return found


def _external_sentence(marker: str) -> str:
  return (
    f'Según la fuente externa [{marker}], hay datos sobre esta cuestión, '
    'aunque habría que contrastarlos.'
  )


def _grounded_sentence(markers: list[str]) -> str:
  if not markers:
    return NO_EVIDENCE
  cited = [markers[0]] if len(markers) == 1 else [markers[0], markers[-1]]
  refs = ' '.join(f'[{m}]' for m in cited)
  return f'Hay respuesta concreta a esta cuestión {refs}.'
