"""Programmatic document fixtures shared by the knowledge tests.

Every builder returns bytes so tests write them under `tmp_path` and no
binary fixture is committed.
"""

from collections.abc import Sequence
from io import BytesIO
from pathlib import Path

from docx import Document as new_docx


def _pdf_string(text: str) -> bytes:
  raw = text.encode('cp1252')
  escaped = raw.replace(b'\\', b'\\\\').replace(b'(', b'\\(')
  return b'(' + escaped.replace(b')', b'\\)') + b')'


def _content_stream(text: str) -> bytes:
  parts = [b'BT /F1 12 Tf 14 TL 72 720 Td']
  for line in text.split('\n'):
    parts.append(_pdf_string(line) + b" '")
  parts.append(b'ET')
  return b'\n'.join(parts)


def pdf_bytes(pages: Sequence[str | None]) -> bytes:
  """A minimal valid PDF; a `None` page has no text layer (as if scanned)."""
  objects: list[bytes] = []
  page_refs: list[int] = []
  next_id = 4
  page_objects: list[tuple[int, bytes]] = []
  for text in pages:
    page_id = next_id
    page_refs.append(page_id)
    page = (
      b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]'
      b' /Resources << /Font << /F1 3 0 R >> >>'
    )
    if text is None:
      page_objects.append((page_id, page + b' >>'))
      next_id += 1
      continue
    content_id = page_id + 1
    stream = _content_stream(text)
    page_objects.append((page_id, page + b' /Contents %d 0 R >>' % content_id))
    page_objects.append(
      (
        content_id,
        b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
      )
    )
    next_id += 2
  kids = b' '.join(b'%d 0 R' % ref for ref in page_refs)
  objects.append(b'<< /Type /Catalog /Pages 2 0 R >>')
  objects.append(
    b'<< /Type /Pages /Kids [' + kids + b'] /Count %d >>' % len(page_refs)
  )
  objects.append(
    b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica'
    b' /Encoding /WinAnsiEncoding >>'
  )
  objects.extend(body for _, body in sorted(page_objects))

  out = bytearray(b'%PDF-1.4\n')
  offsets: list[int] = []
  for number, body in enumerate(objects, start=1):
    offsets.append(len(out))
    out += b'%d 0 obj\n' % number + body + b'\nendobj\n'
  xref_at = len(out)
  out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
  for offset in offsets:
    out += b'%010d 00000 n \n' % offset
  out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (
    len(objects) + 1,
    xref_at,
  )
  return bytes(out)


def docx_bytes(blocks: Sequence[tuple[str, str]]) -> bytes:
  """A DOCX built from `(kind, text)`; kind is `h1`, `h2`, `title` or `p`."""
  document = new_docx()
  for kind, text in blocks:
    if kind == 'title':
      document.add_heading(text, level=0)
    elif kind.startswith('h'):
      document.add_heading(text, level=int(kind[1:]))
    else:
      document.add_paragraph(text)
  buffer = BytesIO()
  document.save(buffer)
  return buffer.getvalue()


def write_fixture(directory: Path, name: str, data: bytes) -> Path:
  """Write `data` to `directory/name` and return the path."""
  path = directory / name
  path.write_bytes(data)
  return path


SAMPLE_MARKDOWN = """Introducción general del programa.

# Vivienda

Construiremos   vivienda pública
en alquiler asequible.


## Alquiler

Topes al alquiler en zonas tensionadas.

```
# not a heading inside code
```

# Empleo

Reducción de la jornada laboral.
"""

SAMPLE_TEXT = (
  'Primera línea del texto.\r\n\r\n\r\nSegundo   párrafo\tcon espacios.\n'
)

CORRUPTED_PDF = b'%PDF-1.4\nthis is not really a pdf at all'
CORRUPTED_DOCX = b'PK\x03\x04 broken zip archive content'
XLSX_LIKE = b'PK\x03\x04 spreadsheet'


def _pdf_from_objects(objects: Sequence[bytes]) -> bytes:
  out = bytearray(b'%PDF-1.4\n')
  offsets: list[int] = []
  for number, body in enumerate(objects, start=1):
    offsets.append(len(out))
    out += b'%d 0 obj\n' % number + body + b'\nendobj\n'
  xref_at = len(out)
  out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
  for offset in offsets:
    out += b'%010d 00000 n \n' % offset
  out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (
    len(objects) + 1,
    xref_at,
  )
  return bytes(out)


def unmapped_font_pdf_bytes(pages: Sequence[tuple[str, str]]) -> bytes:
  """A PDF reproducing the Democracia 21 font problem.

  Each page is `(mac_text, win_text)`: `mac_text` is written with a
  TrueType font that has neither `/ToUnicode` nor `/Encoding`, its bytes
  encoded as MacRoman (pypdf reads them as Latin-1); `win_text` with a
  correctly declared `/WinAnsiEncoding` font, so a page mixes broken and
  valid text exactly like the real document. Lines are split on `\\n`.
  """
  page_count = len(pages)
  first_page = 5
  kids = b' '.join(b'%d 0 R' % (first_page + 2 * n) for n in range(page_count))
  objects = [
    b'<< /Type /Catalog /Pages 2 0 R >>',
    b'<< /Type /Pages /Kids [' + kids + b'] /Count %d >>' % page_count,
    b'<< /Type /Font /Subtype /TrueType /BaseFont /InterTight-Regular'
    b' /FirstChar 32 /LastChar 255 >>',
    b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica'
    b' /Encoding /WinAnsiEncoding >>',
  ]
  for number, (mac_text, win_text) in enumerate(pages):
    parts = [b'BT 14 TL 72 760 Td']
    for font, text, codec in (
      (b'/F1', mac_text, 'mac_roman'),
      (b'/F2', win_text, 'cp1252'),
    ):
      parts.append(font + b' 12 Tf')
      for line in text.split('\n'):
        raw = line.encode(codec)
        escaped = raw.replace(b'\\', b'\\\\').replace(b'(', b'\\(')
        parts.append(b'(' + escaped.replace(b')', b'\\)') + b") '")
    parts.append(b'ET')
    stream = b'\n'.join(parts)
    objects.append(
      b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]'
      b' /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >>'
      b' /Contents %d 0 R >>' % (first_page + 2 * number + 1)
    )
    objects.append(
      b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream'
    )
  return _pdf_from_objects(objects)
