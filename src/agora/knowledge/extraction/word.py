"""DOCX text extraction with python-docx; headings delimit sections."""

from io import BytesIO

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph

from agora.knowledge.errors import CorruptedDocumentError
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.extraction.sections import SectionBuilder
from agora.knowledge.models import DocumentFormat, ExtractedDocument


def _is_heading(paragraph: Paragraph) -> bool:
  style = paragraph.style
  name = (style.name or '') if style is not None else ''
  return name.lower().startswith('heading') or name.lower() == 'title'


def _table_text(table: Table) -> str:
  rows = (' | '.join(cell.text for cell in row.cells) for row in table.rows)
  return '\n'.join(rows)


def extract_docx(data: bytes) -> ExtractedDocument:
  """Extract paragraphs and tables in document order.

  Paragraphs styled `Title` or `Heading N` start a new section named after
  their text; DOCX carries no reliable page numbers, so pages are `None`.
  """
  try:
    document = docx.Document(BytesIO(data))
    builder = SectionBuilder()
    for block in document.iter_inner_content():
      if isinstance(block, Paragraph) and _is_heading(block):
        builder.start_section(normalize_text(block.text) or None)
      elif isinstance(block, Paragraph):
        builder.add(block.text)
      else:
        builder.add(_table_text(block))
  except Exception as error:
    raise CorruptedDocumentError('the DOCX could not be read') from error
  return ExtractedDocument(
    format=DocumentFormat.DOCX, segments=builder.segments()
  )
