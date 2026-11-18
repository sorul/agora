import pytest

from agora.orchestration.correction_stream import CorrectionStream
from agora.orchestration.corrections import (
  CorrectionMarker,
  parse_markers,
  select_corrections,
)
from agora.verification.models import ClaimResolution

CORRECTED = ClaimResolution.CORRECTED
ACKNOWLEDGED = ClaimResolution.ACKNOWLEDGED


def test_markers_are_case_and_space_tolerant() -> None:
  text = (
    '[RECTIFICO V-ab12cd] Me equivoqué. [ reconozco  v - 00FF00 ] y '
    '[Rectifico V-abcdef9] sigo.'
  )

  assert parse_markers(text) == [
    CorrectionMarker('V-ab12cd', CORRECTED),
    CorrectionMarker('V-00ff00', ACKNOWLEDGED),
    CorrectionMarker('V-abcdef9', CORRECTED),
  ]


def test_the_strongest_marker_per_reference_wins() -> None:
  text = '[RECONOZCO V-ab12cd] … [RECTIFICO V-ab12cd] … [RECONOZCO V-ab12cd]'

  assert parse_markers(text) == [CorrectionMarker('V-ab12cd', CORRECTED)]


def test_malformed_markers_are_not_markers() -> None:
  text = (
    'RECTIFICO V-ab12cd sin corchetes, [RECTIFICO V-ab12] corto, '
    '[CORRIJO V-ab12cd] otro verbo, [RECTIFICO ab12cd] sin prefijo.'
  )

  assert parse_markers(text) == []


def corrections_in(text: str) -> list[CorrectionMarker]:
  """What a streamed `text` explicitly corrects or acknowledges."""
  stream = CorrectionStream(500)
  stream.feed(text)
  stream.finish()
  return select_corrections(stream.text, stream.markers)


@pytest.mark.parametrize(
  'sentence',
  [
    'Rectifico mi afirmación anterior sobre las viviendas previstas.',
    'Me corrijo: la cifra no era esa.',
    'Retiro lo que dije sobre el paro.',
    'ME EQUIVOQUE con la cifra de viviendas.',
    'Me equivoqué: la documentación no respalda aquella cifra.',
    'Lo que dije no es correcto lo que dije, perdón.',
    'Quiero rectificar: la cifra era otra.',
  ],
)
def test_rectification_wording_after_the_marker_corrects(
  sentence: str,
) -> None:
  text = f'Primero. [RECTIFICO V-ab12cd] {sentence} Sigo con otra idea.'

  assert corrections_in(text) == [CorrectionMarker('V-ab12cd', CORRECTED)]


def test_a_marker_without_wording_resolves_nothing() -> None:
  assert corrections_in('[RECTIFICO V-ab12cd] Las viviendas son 100.') == []
  assert corrections_in('Texto. [RECONOZCO V-ab12cd]') == []


def test_wording_must_be_in_the_marker_sentence() -> None:
  text = 'Me equivoqué antes. [RECTIFICO V-ab12cd] Las viviendas son 100.'

  assert corrections_in(text) == []


def test_wording_is_matched_as_whole_words() -> None:
  text = '[RECTIFICO V-ab12cd] Los retirados y los reconozcos cobran poco.'

  assert corrections_in(text) == []


def test_acknowledgement_accepts_acknowledging_or_rectifying_wording() -> None:
  for sentence in (
    'Reconozco que la verificación me contradice.',
    'Admito que la cifra está en duda.',
    'Rectifico: no mantengo aquella cifra.',
  ):
    assert corrections_in(f'[RECONOZCO V-ab12cd] {sentence}') == [
      CorrectionMarker('V-ab12cd', ACKNOWLEDGED)
    ]


def test_a_correction_needs_rectifying_wording() -> None:
  text = '[RECTIFICO V-ab12cd] Reconozco que la verificación me contradice.'

  assert corrections_in(text) == []


def test_the_strongest_valid_marker_per_reference_wins() -> None:
  upgraded = (
    '[RECONOZCO V-ab12cd] Reconozco el error. '
    '[RECTIFICO V-ab12cd] Rectifico la cifra.'
  )
  unsupported = (
    '[RECTIFICO V-ab12cd] La cifra es otra. '
    '[RECONOZCO V-ab12cd] Admito el error.'
  )

  assert corrections_in(upgraded) == [CorrectionMarker('V-ab12cd', CORRECTED)]
  assert corrections_in(unsupported) == [
    CorrectionMarker('V-ab12cd', ACKNOWLEDGED)
  ]


def test_grouped_markers_share_the_following_sentence() -> None:
  text = '[RECTIFICO V-ab12cd] [RECTIFICO V-00ff00] Rectifico dos afirmaciones.'

  assert corrections_in(text) == [
    CorrectionMarker('V-ab12cd', CORRECTED),
    CorrectionMarker('V-00ff00', CORRECTED),
  ]
