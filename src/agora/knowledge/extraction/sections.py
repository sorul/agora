"""Accumulates paragraphs into section-scoped segments."""

from agora.knowledge.errors import EmptyDocumentError
from agora.knowledge.extraction.normalize import normalize_text
from agora.knowledge.models import ExtractedSegment


class SectionBuilder:
  """Collects paragraphs under the current section heading.

  Sections without body text are dropped; text before the first heading
  belongs to a section `None`.
  """

  def __init__(self) -> None:
    self._section: str | None = None
    self._paragraphs: list[str] = []
    self._segments: list[ExtractedSegment] = []

  def start_section(self, title: str | None) -> None:
    self._flush()
    self._section = title

  def add(self, paragraph: str) -> None:
    self._paragraphs.append(paragraph)

  def segments(self) -> tuple[ExtractedSegment, ...]:
    """The collected segments; raises `EmptyDocumentError` when none."""
    self._flush()
    if not self._segments:
      raise EmptyDocumentError('the document has no text')
    return tuple(self._segments)

  def _flush(self) -> None:
    text = normalize_text('\n\n'.join(self._paragraphs))
    self._paragraphs = []
    if text:
      self._segments.append(ExtractedSegment(text=text, section=self._section))
