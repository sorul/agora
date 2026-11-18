from agora.orchestration.corrections import CorrectionMarker, parse_markers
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
