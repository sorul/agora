"""Grounded behavior of the deterministic Spanish responder."""

import json
import re

from agora.llm.fake_responder import (
  NO_OWN_DOCUMENTS,
  RECTIFICATION_SENTENCE,
  SpanishDebateResponder,
)
from agora.llm.ports import ChatMessage, LLMRequest
from agora.orchestration.correction_stream import METADATA_SENTINEL
from agora.orchestration.grounding import declares_missing_evidence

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


def test_prompts_without_a_block_are_answered_without_evidence() -> None:
  text = SpanishDebateResponder()(request('Pregunta sin documentos'))

  assert MARKER.findall(text) == []
  assert '[sin verificar]' in text


OFFICIAL_CLAIMS = (
  'nuestro programa',
  'proponemos',
  'nuestra propuesta',
  'oficial',
  'defendiendo',
)

ROSTER = (
  'Participantes:\n- @PSOE — PSOE\n- @PODEMOS — Podemos\n'
  '- @D21 — Democracia 21\n- @FA — Frente Amplio'
)


def real_request(
  user: str, *, own: str, max_words: int = 80, roster: str = ROSTER
) -> LLMRequest:
  return LLMRequest(
    messages=(
      ChatMessage(role='system', content=roster),
      ChatMessage(role='user', content=user),
    ),
    metadata={
      'agent_id': own.lower(),
      'agent_acronym': own,
      'max_words': str(max_words),
    },
  )


def test_interventions_are_hypothetical_never_official() -> None:
  responder = SpanishDebateResponder()

  for n in range(30):
    text = responder(real_request(f'Pregunta {n}', own='PSOE'))
    lowered = text.lower()
    assert not [c for c in OFFICIAL_CLAIMS if c in lowered], text
    assert '[hipotético]' in text


def test_mentions_use_real_handles() -> None:
  responder = SpanishDebateResponder()

  roster = '- @PSOE — PSOE\n- @PODEMOS — Podemos\n- @D21 — Democracia 21'

  texts = [
    responder(real_request('Pregunta', own='PSOE', roster=roster))
    for _ in range(6)
  ]

  # Every third call (2nd, 5th) addresses someone other than the speaker.
  mentions = re.findall(r'Pregunto a @([A-Z0-9]+):', ' '.join(texts))
  assert len(mentions) == 2
  assert set(mentions) <= {'PODEMOS', 'D21'}


def test_flags_missing_own_party_documents() -> None:
  responder = SpanishDebateResponder()

  own = responder(real_request(BLOCK, own='PFN'))
  other = responder(real_request(BLOCK, own='VOX'))

  assert NO_OWN_DOCUMENTS not in own
  assert NO_OWN_DOCUMENTS in other
  assert 'No consta documentación' not in other
  assert declares_missing_evidence(other)
  assert not declares_missing_evidence(own)
  assert MARKER.findall(other) == ['[F1]', '[F3]']


def test_rectifies_an_own_open_contradicted_claim() -> None:
  feedback = (
    'Pregunta\n\nVerificación independiente acumulada (…):\n'
    '- [V-ab12cd] Tu afirmación (ronda 1) — Contradicha: «X». Explicación.\n'
    '- [V-0f0f0f] Tu afirmación (ronda 2) — Contradicha, reconocida sin '
    'rectificar: «Y». Explicación.\n\n' + BLOCK
  )
  others_only = feedback.replace('Tu afirmación', 'Afirmación de @UFS')
  without = 'Pregunta\n\n' + BLOCK

  acknowledged = SpanishDebateResponder()(request(feedback))
  plain = SpanishDebateResponder()(request(others_only))

  # Only the open own claim is corrected: unusual wording in the text,
  # the reference only in the trailing metadata block.
  visible, sentinel, block = acknowledged.partition(METADATA_SENTINEL)
  assert sentinel and visible.startswith(RECTIFICATION_SENTENCE)
  assert 'V-' not in visible
  assert json.loads(block) == {
    'correcciones': [{'ref': 'V-ab12cd', 'tipo': 'rectifica'}]
  }
  assert RECTIFICATION_SENTENCE not in plain and METADATA_SENTINEL not in plain
  # A prompt without findings gets the same output as before.
  assert SpanishDebateResponder()(request(without)) == (
    SpanishDebateResponder()(request(without))
  )
  assert MARKER.findall(acknowledged) == ['[F1]', '[F3]']


def test_the_correction_wording_avoids_any_rectifying_lexicon() -> None:
  folded = RECTIFICATION_SENTENCE.casefold()
  for word in ('rectific', 'corrij', 'retiro', 'equivoqu', 'reconozco'):
    assert word not in folded


def test_the_block_follows_the_visible_word_limit() -> None:
  feedback = (
    'Pregunta\n\nVerificación independiente acumulada (…):\n'
    '- [V-ab12cd] Tu afirmación (ronda 1) — Contradicha: «X». E.\n\n' + BLOCK
  )
  out = SpanishDebateResponder()(request(feedback, max_words=5))

  visible, sentinel, _ = out.partition(METADATA_SENTINEL)
  assert sentinel and len(visible.split()) == 5
