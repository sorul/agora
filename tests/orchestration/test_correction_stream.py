"""Deterministic removal of correction markers from a streamed turn."""

import pytest

from agora.orchestration.correction_stream import (
  MARKER_MAX_CHARS,
  CorrectionStream,
  MarkerFilter,
  PositionedMarker,
)
from agora.verification.models import ClaimResolution

CORRECTED = ClaimResolution.CORRECTED
ACKNOWLEDGED = ClaimResolution.ACKNOWLEDGED


def stream(
  chunks: list[str], *, max_words: int = 200
) -> tuple[list[str], CorrectionStream]:
  """The published tokens (empty ones skipped) and the stream."""
  limited = CorrectionStream(max_words)
  tokens = [limited.feed(chunk) for chunk in chunks]
  if not limited.truncated:
    tokens.append(limited.finish())
  return [t for t in tokens if t], limited


def by_char(text: str) -> list[str]:
  return list(text)


def test_a_marker_split_across_chunks_is_removed() -> None:
  chunks = [
    'Texto previo. [RECT',
    'IFICO V-ab',
    '12cd] Rectifico mi',
    ' afirmación anterior.',
  ]

  tokens, limited = stream(chunks)

  visible = 'Texto previo. Rectifico mi afirmación anterior.'
  assert ''.join(tokens) == limited.text == visible
  assert not any('[' in t or 'V-' in t for t in tokens)
  [marker] = limited.markers
  assert (marker.ref, marker.resolution) == ('V-ab12cd', CORRECTED)
  assert visible[marker.offset :].lstrip().startswith('Rectifico mi')


@pytest.mark.parametrize(
  ('text', 'visible'),
  [
    ('a [RECTIFICO V-abcdef] b', 'a b'),
    ('[RECTIFICO V-abcdef] Rectifico.', 'Rectifico.'),
    ('a [ reconozco  v - 00FF00 ] b', 'a b'),
    ('a [RECONOZCO V-abcdef] [RECTIFICO V-123456] b', 'a b'),
    ('a[RECTIFICO V-abcdef]b', 'ab'),
    ('[[RECTIFICO V-abcdef] x', '[x'),
    ('fin [RECTIFICO V-abcdef]', 'fin'),
  ],
)
def test_only_well_formed_markers_and_one_space_are_removed(
  text: str, visible: str
) -> None:
  for chunks in ([text], by_char(text)):
    tokens, limited = stream(chunks)
    assert ''.join(tokens) == limited.text == visible
    assert limited.markers


@pytest.mark.parametrize(
  'text',
  [
    'Según [F1] y [E2], [sin verificar].',
    '[RECTIFICO V-ab12] demasiado corto.',
    '[CORRIJO V-ab12cd] otro verbo.',
    '[RECTIFICO ab12cd] sin prefijo.',
    'RECTIFICO V-ab12cd sin corchetes.',
    '[RECTIFICO V-abcdefg] no hexadecimal.',
    '[RECTIFICOV-abcdef] sin espacio.',
    f'[RECTIFICO V-{"a" * 65}] demasiado largo.',
    '[RECTIFICO V-abcdef sin cierre.',
    'Hola [RECTIFICO V-abcdef',
    '[V-abcdef] referencia suelta.',
    '[',
    '[[[ ]]]',
  ],
)
def test_lookalikes_pass_through_unchanged(text: str) -> None:
  for chunks in ([text], by_char(text)):
    tokens, limited = stream(chunks)
    assert ''.join(tokens) == limited.text == text.strip()
    assert limited.markers == []


def test_the_buffer_is_bounded() -> None:
  text = '[RECTIFICO' + ' ' * (MARKER_MAX_CHARS * 2) + 'V-abcdef] x'
  filter = MarkerFilter()
  released = ''
  for n, char in enumerate(text, start=1):
    released += ''.join(s for s in filter.feed(char) if isinstance(s, str))
    # Never more than the longest marker is held back.
    assert n - len(released) <= MARKER_MAX_CHARS
  released += ''.join(s for s in filter.flush() if isinstance(s, str))
  assert released == text


def test_the_word_limit_counts_visible_words_only() -> None:
  tokens, limited = stream(
    ['[RECTIFICO V-abcdef] uno dos tres cuatro'], max_words=3
  )

  assert ''.join(tokens) == limited.text == 'uno dos tres'
  assert limited.truncated
  assert limited.markers == [PositionedMarker('V-abcdef', CORRECTED, 0)]


def test_markers_after_the_word_limit_are_dropped() -> None:
  _, limited = stream(
    ['uno dos tres [RECONOZCO V-abcdef] Reconozco.'], max_words=2
  )

  assert limited.text == 'uno dos'
  assert limited.markers == []


def test_marker_offsets_point_into_the_visible_text() -> None:
  text = (
    'Uno. [RECONOZCO V-abcdef] Reconozco algo. Dos. [RECTIFICO V-123456] X.'
  )

  _, limited = stream(by_char(text))

  assert limited.text == 'Uno. Reconozco algo. Dos. X.'
  first, second = limited.markers
  assert first == PositionedMarker('V-abcdef', ACKNOWLEDGED, 4)
  assert second == PositionedMarker('V-123456', CORRECTED, 25)
  assert limited.text[second.offset :].strip() == 'X.'
