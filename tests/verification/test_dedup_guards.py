"""Verifier probes (phase 6.1): dedup never merges opposite or less
specific propositions, so a verdict is never reused for another claim."""

import pytest

from agora.verification.dedup import equivalent
from agora.verification.models import ClaimKind


@pytest.mark.parametrize(
  ('a', 'b', 'kind'),
  [
    (
      'El PP propone aumentar la financiación de la sanidad pública en '
      'Andalucía y Madrid durante la legislatura',
      'El PP propone reducir la financiación de la sanidad pública en '
      'Andalucía y Madrid durante la legislatura',
      ClaimKind.PARTY_POSITION,
    ),
    (
      'El paro subió en España durante 2024 según la encuesta de población '
      'activa oficial',
      'El paro bajó en España durante 2024 según la encuesta de población '
      'activa oficial',
      ClaimKind.FACTUAL,
    ),
    (
      'El PP propone construir 50.000 viviendas públicas en Madrid',
      'El PP propone construir viviendas públicas en Madrid',
      ClaimKind.PARTY_POSITION,
    ),
  ],
)
def test_opposite_or_less_specific_claims_are_not_equivalent(
  a: str, b: str, kind: ClaimKind
) -> None:
  assert not equivalent(a, b, kind)


def test_a_party_position_may_omit_only_the_program_year() -> None:
  assert equivalent(
    'El programa de 2026 de Democracia 21 propone abrir quirófanos por las'
    ' tardes con prioridad para la sanidad pública',
    'Democracia 21 propone abrir quirófanos por las tardes con prioridad'
    ' para la sanidad pública',
    ClaimKind.PARTY_POSITION,
  )
