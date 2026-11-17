"""Deterministic Spanish responder that makes offline debates readable.

Used by the `fake` backend. Output varies per call and per speaker, is
fully reproducible for the same sequence of requests, never exceeds the
word limit, and every third call addresses another participant with an
`@ACRONYM` mention so the coordinator's reply rules get exercised.

Word limit: `metadata['max_words']` when present, else `max_tokens`
divided by the words-to-tokens factor, else 80. Mention candidates are the
`@ACRONYM` tokens found in the prompt, minus `metadata['agent_acronym']`.

Documentary prompts (a `<documentos>` block in the last message) get a
grounded answer: it cites the first and the last marker listed in the
block (`[F1]`, `[Fn]`), adds a `[sin verificar]` sentence and never cites
a marker that was not provided. With an empty block it cites nothing and
marks its claim `[sin verificar]`.
"""

import hashlib
import math
import re
from decimal import Decimal

from agora.llm.ports import LLMRequest

_MENTION = re.compile(r'@([A-Z]{2,5})\b')
_EVIDENCE_OPEN = '<documentos>'
_EVIDENCE_CLOSE = '</documentos>'
_UNVERIFIED = 'Su efecto real está [sin verificar].'
_LISTED_MARKER = re.compile(r'^\[(F\d+)\]', re.MULTILINE)
_DEFAULT_MAX_WORDS = 80

_OPENERS = (
  'Gracias por la pregunta.',
  'Quiero empezar con una idea sencilla.',
  'Permítanme ser claro desde el principio.',
  'Escucho con atención, pero discrepo.',
  'Vayamos a lo concreto.',
)
_BODY = (
  'Necesitamos medidas que se puedan evaluar con datos públicos cada año.',
  'Cualquier propuesta debe explicar cómo se financia y en qué plazo.',
  'Las familias esperan soluciones prácticas, no promesas abstractas.',
  'Proponemos un plan gradual con objetivos medibles y revisión periódica.',
  'El equilibrio entre territorios tiene que estar en el centro del debate.',
  'Sin acuerdos amplios, ninguna reforma resistirá un cambio de gobierno.',
  'La administración debe ser más ágil y rendir cuentas con transparencia.',
  'Conviene escuchar a quienes trabajan cada día en este sector.',
  'Hay que proteger a los colectivos más vulnerables durante la transición.',
  'La innovación puede ayudar, siempre que llegue a toda la ciudadanía.',
)
_CLOSERS = (
  'Esa es nuestra propuesta.',
  'Ahí está la diferencia entre nuestras posiciones.',
  'Seguiremos defendiendo este enfoque.',
  'Estamos abiertos a mejorarla con argumentos.',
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

  def __call__(self, request: LLMRequest) -> str:
    self._calls += 1
    seed = self._seed(request)
    sentences = [_OPENERS[seed % len(_OPENERS)]]
    target = self._calls if self._calls % 3 == 2 else None
    if target is not None:
      candidates = self._candidates(request)
      if candidates:
        addressee = candidates[seed % len(candidates)]
        question = _QUESTIONS[seed % len(_QUESTIONS)]
        sentences = [f'Pregunto a @{addressee}: {question}', *sentences]
    evidence = self._evidence_markers(request)
    if evidence is not None:
      # Before the opener so short word limits keep the citation.
      sentences[-1:-1] = [_grounded_sentence(evidence), _UNVERIFIED]
    for offset in range(1 + seed % 3):
      sentences.append(_BODY[(seed // 7 + offset * 3) % len(_BODY)])
    sentences.append(_CLOSERS[(seed // 11) % len(_CLOSERS)])
    words = ' '.join(sentences).split()
    return ' '.join(words[: self._max_words(request)])

  def _seed(self, request: LLMRequest) -> int:
    speaker = request.metadata.get('agent_id', '')
    last = request.messages[-1].content
    digest = hashlib.sha256(f'{self._calls}|{speaker}|{last}'.encode())
    return int.from_bytes(digest.digest()[:8], 'big')

  def _max_words(self, request: LLMRequest) -> int:
    explicit = request.metadata.get('max_words')
    if explicit is not None and explicit.isdigit():
      return max(1, int(explicit))
    if request.max_tokens is not None:
      return max(1, math.floor(request.max_tokens / self._factor))
    return _DEFAULT_MAX_WORDS

  @staticmethod
  def _evidence_markers(request: LLMRequest) -> list[str] | None:
    """Markers of the evidence block, or `None` without a block."""
    last = request.messages[-1].content
    start = last.rfind(_EVIDENCE_OPEN)
    end = last.rfind(_EVIDENCE_CLOSE)
    if start < 0 or end < start:
      return None
    return _LISTED_MARKER.findall(last[start:end])

  @staticmethod
  def _candidates(request: LLMRequest) -> list[str]:
    own = request.metadata.get('agent_acronym')
    found: list[str] = []
    for message in request.messages:
      for acronym in _MENTION.findall(message.content):
        if acronym != own and acronym not in found:
          found.append(acronym)
    return found


def _grounded_sentence(markers: list[str]) -> str:
  if not markers:
    return 'No dispongo de documentos para respaldarlo [sin verificar].'
  cited = [markers[0]] if len(markers) == 1 else [markers[0], markers[-1]]
  refs = ' y '.join(f'[{m}]' for m in cited)
  return f'Según {refs}, los documentos tratan esta cuestión.'
