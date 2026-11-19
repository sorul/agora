"""Historical inline correction markers (read-only) and their place
in the structured protocol."""

from agora.orchestration.correction_stream import CorrectionStream
from agora.orchestration.corrections import (
  CorrectionMarker,
  parse_markers,
  parse_metadata,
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


def test_legacy_markers_in_new_output_resolve_nothing() -> None:
  """The wording gate is gone: an inline marker, even backed by explicit
  rectifying wording, is only removed from the text."""
  stream = CorrectionStream(500)
  text = '[RECTIFICO V-ab12cd] Rectifico mi afirmación anterior.'

  visible = stream.feed(text) + stream.finish()

  assert visible == 'Rectifico mi afirmación anterior.'
  assert stream.legacy_markers == [CorrectionMarker('V-ab12cd', CORRECTED)]
  assert stream.metadata is None
  assert parse_metadata(stream.metadata) == []
