"""Deterministic Spanish responder that makes offline debates readable.

Used by the `fake` backend. Output varies per call and per speaker, is
fully reproducible for the same sequence of requests, never exceeds the
word limit, and every third call addresses another participant with an
`@ACRONYM` mention so the coordinator's reply rules get exercised.

Word limit: `metadata['max_words']` when present, else `max_tokens`
divided by the words-to-tokens factor, else 80. Mention candidates are the
`@ACRONYM` tokens found in the prompt, minus `metadata['agent_acronym']`.
"""

import hashlib
import math
import re
from decimal import Decimal

from agora.llm.ports import LLMRequest

_MENTION = re.compile(r'@([A-Z]{2,5})\b')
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
  def _candidates(request: LLMRequest) -> list[str]:
    own = request.metadata.get('agent_acronym')
    found: list[str] = []
    for message in request.messages:
      for acronym in _MENTION.findall(message.content):
        if acronym != own and acronym not in found:
          found.append(acronym)
    return found
