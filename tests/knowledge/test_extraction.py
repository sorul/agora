from pathlib import Path

import pytest

from agora.knowledge.errors import (
  CorruptedDocumentError,
  EmptyDocumentError,
  ExtractionError,
  ScannedDocumentError,
  UnsupportedFormatError,
)
from agora.knowledge.extraction import (
  LocalTextExtractor,
  detect_format,
  extract_document,
)
from agora.knowledge.models import DocumentFormat, IngestionErrorCode
from agora.knowledge.ports import TextExtractor
from tests.knowledge.fixtures import (
  CORRUPTED_DOCX,
  CORRUPTED_PDF,
  SAMPLE_MARKDOWN,
  SAMPLE_TEXT,
  XLSX_LIKE,
  docx_bytes,
  pdf_bytes,
  write_fixture,
)


def test_local_extractor_implements_port() -> None:
  extractor: TextExtractor = LocalTextExtractor()

  assert isinstance(extractor, LocalTextExtractor)


@pytest.mark.parametrize(
  ('filename', 'data', 'expected'),
  [
    ('a.pdf', pdf_bytes(['x']), DocumentFormat.PDF),
    ('a.TXT', b'x', DocumentFormat.TXT),
    ('a.md', b'x', DocumentFormat.MARKDOWN),
    ('a.markdown', b'x', DocumentFormat.MARKDOWN),
    ('a.docx', docx_bytes([('p', 'x')]), DocumentFormat.DOCX),
  ],
)
def test_detects_format(
  filename: str, data: bytes, expected: DocumentFormat
) -> None:
  assert detect_format(filename, data) is expected


def test_pdf_keeps_page_numbers_and_skips_blank_pages(tmp_path: Path) -> None:
  path = write_fixture(
    tmp_path,
    'programa.pdf',
    pdf_bytes(['Vivienda   pública\nen alquiler', None, 'Empleo digno']),
  )
  before = path.read_bytes()

  extracted = extract_document(path.read_bytes(), path.name)

  assert extracted.format is DocumentFormat.PDF
  assert extracted.page_count == 3
  assert [(s.page, s.text) for s in extracted.segments] == [
    # The wrapped line is joined (Phase 6.1); the page stays 1.
    (1, 'Vivienda pública en alquiler'),
    (3, 'Empleo digno'),
  ]
  assert all(s.section is None for s in extracted.segments)
  assert path.read_bytes() == before


def test_pdf_without_text_layer_is_scanned() -> None:
  with pytest.raises(ScannedDocumentError) as caught:
    extract_document(pdf_bytes([None, None]), 'escaneado.pdf')

  assert caught.value.code is IngestionErrorCode.SCANNED


@pytest.mark.parametrize(
  ('filename', 'data'),
  [
    ('roto.pdf', CORRUPTED_PDF),
    ('falso.pdf', b'not a pdf at all'),
    ('roto.docx', CORRUPTED_DOCX),
    ('falso.docx', b'plain text'),
    ('binario.txt', b'abc\x00\x01\x02def'),
  ],
)
def test_corrupted_documents(filename: str, data: bytes) -> None:
  with pytest.raises(CorruptedDocumentError) as caught:
    extract_document(data, filename)

  assert caught.value.code is IngestionErrorCode.CORRUPTED


@pytest.mark.parametrize(
  ('filename', 'data'),
  [
    ('vacio.txt', b''),
    ('blanco.md', b'  \n\n\t  \n'),
    ('vacio.pdf', b''),
    ('vacio.docx', docx_bytes([('p', '   ')])),
  ],
)
def test_empty_documents(filename: str, data: bytes) -> None:
  with pytest.raises(EmptyDocumentError) as caught:
    extract_document(data, filename)

  assert caught.value.code is IngestionErrorCode.EMPTY


@pytest.mark.parametrize('filename', ['hoja.xlsx', 'sin_extension', 'a.exe'])
def test_unsupported_formats(filename: str) -> None:
  with pytest.raises(UnsupportedFormatError) as caught:
    extract_document(XLSX_LIKE, filename)

  assert caught.value.code is IngestionErrorCode.UNSUPPORTED
  assert isinstance(caught.value, ExtractionError)


def test_docx_sections_follow_headings(tmp_path: Path) -> None:
  data = docx_bytes(
    [
      ('title', 'Programa ficticio'),
      ('p', 'Presentación del programa.'),
      ('h1', 'Vivienda'),
      ('p', 'Parque   público de alquiler.'),
      ('p', 'Rehabilitación energética.'),
      ('h2', 'Alquiler'),
      ('p', 'Topes en zonas tensionadas.'),
      ('h1', 'Empleo'),
    ]
  )
  path = write_fixture(tmp_path, 'programa.docx', data)

  extracted = extract_document(path.read_bytes(), path.name)

  assert extracted.format is DocumentFormat.DOCX
  assert extracted.page_count is None
  assert [(s.section, s.text, s.page) for s in extracted.segments] == [
    ('Programa ficticio', 'Presentación del programa.', None),
    (
      'Vivienda',
      'Parque público de alquiler.\n\nRehabilitación energética.',
      None,
    ),
    ('Alquiler', 'Topes en zonas tensionadas.', None),
  ]
  assert path.read_bytes() == data


def test_markdown_sections_follow_headings() -> None:
  extracted = extract_document(SAMPLE_MARKDOWN.encode(), 'programa.md')

  assert extracted.format is DocumentFormat.MARKDOWN
  assert [s.section for s in extracted.segments] == [
    None,
    'Vivienda',
    'Alquiler',
    'Empleo',
  ]
  assert all(s.page is None for s in extracted.segments)
  assert extracted.segments[1].text == (
    'Construiremos vivienda pública\nen alquiler asequible.'
  )
  assert '# not a heading inside code' in extracted.segments[2].text


def test_text_is_normalized_without_page_metadata() -> None:
  extracted = extract_document(SAMPLE_TEXT.encode(), 'notas.txt')

  [segment] = extracted.segments
  assert segment.page is None
  assert segment.section is None
  assert segment.text == (
    'Primera línea del texto.\n\nSegundo párrafo con espacios.'
  )


def test_text_decoding_fallbacks() -> None:
  bom = extract_document('﻿Hola'.encode(), 'bom.txt')
  latin = extract_document('Señal'.encode('latin-1'), 'latin.txt')

  assert bom.segments[0].text == 'Hola'
  assert latin.segments[0].text == 'Señal'
