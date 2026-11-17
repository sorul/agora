"""Grounded behavior of the deterministic Spanish responder."""

import re

from agora.llm.fake_responder import SpanishDebateResponder
from agora.llm.ports import ChatMessage, LLMRequest

MARKER = re.compile(r'\[F\d+\]')


def request(user: str, max_words: int = 60) -> LLMRequest:
  return LLMRequest(
    messages=(
      ChatMessage(role='system', content='Reglas'),
      ChatMessage(role='user', content=user),
    ),
    metadata={'agent_id': 'p1', 'max_words': str(max_words)},
  )


BLOCK = (
  'Pregunta\n\n<documentos>\n[F1] (archivo: a.txt, partido: PFN)\nUno\n\n'
  '[F2] (archivo: b.txt, partido: UFS)\nDos (F9)\n\n'
  '[F3] (archivo: c.txt, partido: sin partido)\nTres\n</documentos>'
)


def test_cites_first_and_last_provided_markers_only() -> None:
  responder = SpanishDebateResponder()

  for _ in range(5):
    text = responder(request(BLOCK))
    assert MARKER.findall(text) == ['[F1]', '[F3]']
    assert '[sin verificar]' in text


def test_single_passage_is_cited_once() -> None:
  block = '<documentos>\n[F1] (archivo: a.txt)\nUno\n</documentos>'

  text = SpanishDebateResponder()(request(block))

  assert MARKER.findall(text) == ['[F1]']


def test_without_evidence_it_cites_nothing_and_marks_unverified() -> None:
  block = (
    '<documentos>\nNo se han recuperado documentos relevantes para este '
    'turno.\n</documentos>'
  )

  text = SpanishDebateResponder()(request(block))

  assert MARKER.findall(text) == []
  assert '[sin verificar]' in text


def test_grounded_answers_respect_the_word_limit() -> None:
  responder = SpanishDebateResponder()

  for limit in (5, 12, 25):
    assert len(responder(request(BLOCK, limit)).split()) <= limit


def test_simulation_prompts_get_no_markers() -> None:
  text = SpanishDebateResponder()(request('Pregunta sin documentos'))

  assert MARKER.findall(text) == []
  assert '[sin verificar]' not in text
