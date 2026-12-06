"""PDF extraction repairs (Phase 6.1, S4): MacRoman fonts read as
Latin-1, running headers and footers, wrapped lines, quality report."""

import json
import logging
from pathlib import Path

import pytest

from agora.knowledge.extraction import extract_document
from agora.knowledge.extraction.layout import (
  join_wrapped_lines,
  strip_running_lines,
)
from agora.knowledge.extraction.mojibake import repair_mojibake
from agora.knowledge.extraction.pdf import extract_pdf_with_quality
from agora.knowledge.quality import count_characters, is_suspicious
from tests.knowledge.fixtures import pdf_bytes, unmapped_font_pdf_bytes

FIXTURE = (
  Path(__file__).parents[1] / 'fixtures/extraction/democracia21_mojibake.json'
)
CASES = json.loads(FIXTURE.read_text(encoding='utf-8'))


def test_real_corrupted_lines_are_repaired_as_one_document() -> None:
  raw = '\n'.join(case['raw'] for case in CASES['cases'])
  expected = '\n'.join(case['expected'] for case in CASES['cases'])

  assert repair_mojibake(raw) == expected


@pytest.mark.parametrize('case', CASES['cases'])
def test_each_line_is_repaired_in_a_document_with_the_signature(
  case: dict[str, str],
) -> None:
  assert repair_mojibake(case['raw'], signature=True) == case['expected']


@pytest.mark.parametrize('text', CASES['untouched'])
def test_valid_accented_text_is_never_altered(text: str) -> None:
  assert repair_mojibake(text) == text


def test_uppercase_lookalikes_need_the_document_signature() -> None:
  # `GESTIîN` alone has no C1 control: not provably broken, kept as is.
  assert repair_mojibake('GESTIîN') == 'GESTIîN'
  assert repair_mojibake('GESTIîN', signature=True) == 'GESTIÓN'


def test_pdf_font_without_unicode_mapping_is_decoded_as_mac_roman() -> None:
  data = unmapped_font_pdf_bytes(
    [
      (
        'QUE CADA EURO SALVE VIDAS: GESTIÓN INTELIGENTE\n'
        'Tu Historial Clínico — quirófanos, Máximo, Reinversión',
        'Sanidad pública y ENERGÉTICA: año, cigüeña',
      ),
      ('SANIDAD PÚBLICA A LO MÁS ALTO', 'Página con texto válido: ñandú'),
    ]
  )

  extraction = extract_pdf_with_quality(data)

  pages = [(s.page, s.text) for s in extraction.document.segments]
  assert pages == [
    (
      1,
      'QUE CADA EURO SALVE VIDAS: GESTIÓN INTELIGENTE\n'
      'Tu Historial Clínico — quirófanos, Máximo, Reinversión\n'
      'Sanidad pública y ENERGÉTICA: año, cigüeña',
    ),
    (2, 'SANIDAD PÚBLICA A LO MÁS ALTO\nPágina con texto válido: ñandú'),
  ]
  quality = extraction.quality
  assert quality.repaired_fonts == 1
  assert quality.before.c1_controls > 0
  assert quality.after.suspicious == 0
  assert quality.was_suspicious
  assert not quality.suspicious


def test_valid_pdf_is_not_repaired() -> None:
  data = pdf_bytes(['Gestión pública, ENERGÉTICA y año.', 'Más texto.'])

  extraction = extract_pdf_with_quality(data)

  assert [s.text for s in extraction.document.segments] == [
    'Gestión pública, ENERGÉTICA y año.',
    'Más texto.',
  ]
  assert extraction.quality.repaired_fonts == 0
  assert extraction.quality.before.suspicious == 0
  assert not extraction.quality.suspicious


def test_suspicious_extraction_is_logged_as_a_warning(
  caplog: pytest.LogCaptureFixture,
) -> None:
  # Control characters are no known mojibake: the text stays flagged.
  data = unmapped_font_pdf_bytes([('', 'Texto\x01\x02\x03\x04 roto.')])

  with caplog.at_level(logging.WARNING, 'agora.knowledge.extraction.pdf'):
    extraction = extract_pdf_with_quality(data)

  assert extraction.quality.suspicious
  assert 'suspicious PDF extraction' in caplog.text


def test_quality_counts_flag_broken_text_only() -> None:
  broken = count_characters('GESTIîN y gesti\x97n ' * 20)
  valid = count_characters('GESTIÓN y gestión, ENERGÉTICA. ' * 20)

  assert broken.c1_controls == 20
  assert broken.case_anomalies == 20
  assert is_suspicious(broken)
  assert valid.suspicious == 0
  assert not is_suspicious(valid)


def test_running_headers_and_page_numbers_are_removed() -> None:
  pages = [
    f'Sanidad Pública: Cuidar a Quienes Nos Cuidan\nwww.democracia21.es\n'
    f'Contenido propio de la página {n}.\n{n}'
    for n in range(1, 7)
  ]

  cleaned, removed = strip_running_lines(pages)

  assert cleaned == [f'Contenido propio de la página {n}.' for n in range(1, 7)]
  assert removed == 18


def test_section_running_title_on_consecutive_pages_is_removed() -> None:
  pages = [
    *(f'España Limpia\nTexto {n} de la sección.' for n in range(3)),
    *(f'Vivienda\nTexto {n} de otra sección.' for n in range(3)),
    'Una página suelta con Vivienda en el texto.',
    'Otra página distinta.',
  ]

  cleaned, _ = strip_running_lines(pages)

  assert cleaned[:6] == [
    *(f'Texto {n} de la sección.' for n in range(3)),
    *(f'Texto {n} de otra sección.' for n in range(3)),
  ]
  assert cleaned[6:] == pages[6:]


def test_short_documents_keep_their_lines() -> None:
  pages = ['Título\nUno.', 'Título\nDos.']

  assert strip_running_lines(pages) == (pages, 0)


def test_hyphenated_and_wrapped_lines_are_joined() -> None:
  text = (
    'Aprobaremos una reforma anti-\ncipada para todo el\nterritorio y los '
    'deci-\nsiones del Par -\ntido.\n\nNuevo párrafo.\nOtra línea\n'
    '- elemento de lista\n1. primer punto'
  )

  joined, count = join_wrapped_lines(text)

  assert joined == (
    'Aprobaremos una reforma anticipada para todo el territorio y los '
    'decisiones del Partido.\n\nNuevo párrafo.\nOtra línea\n'
    '- elemento de lista\n1. primer punto'
  )
  assert count == 4


def test_pdf_pages_keep_their_numbers_after_cleanup() -> None:
  pages: list[str | None] = [
    f'Programa electoral\nTexto de la pagina {n} que sigue\n'
    f'en otra linea distinta {n * 7} del texto.'
    for n in range(1, 5)
  ]
  pages.insert(2, None)

  extracted = extract_document(pdf_bytes(pages), 'programa.pdf')

  assert [(s.page, s.text) for s in extracted.segments] == [
    (
      n,
      f'Texto de la pagina {m} que sigue en otra linea distinta {m * 7} '
      'del texto.',
    )
    for n, m in ((1, 1), (2, 2), (4, 3), (5, 4))
  ]


@pytest.mark.parametrize(
  'text',
  [
    'El maître del restaurante.',
    'El Ñandú es un ave.',
    'Un ñu y un Ñu.',
    'CAFÉ… y más',
    'La ÒPERA del CONSELL i la FUNDACIÓ',
    'ÒHola mÓn',
    'PAÑUELO y GARANTÍA',
  ],
)
def test_genuine_text_survives_a_document_signature(text: str) -> None:
  # Verifier probe (phase 6.1): a document-wide signature must not turn
  # genuine Latin-1 letters into punctuation.
  assert repair_mojibake(text, signature=True) == text


def test_spaced_and_glued_em_dashes_and_quotes_are_still_repaired() -> None:
  text = 'La sanidad Ñ dijo Ñ es públicaÑy gratuita. ÒNuestro modeloÓ.'
  assert repair_mojibake(text, signature=True) == (
    'La sanidad — dijo — es pública—y gratuita. “Nuestro modelo”.'
  )
