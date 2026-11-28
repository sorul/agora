"""Every local citation of an intervention carries its `[Fn]` marker
(brief §10): stored for new rows, inferred and flagged for historical
ones, so claims, reference ids and sources map unambiguously."""

from agora.api.schemas import InterventionOut, citation_markers
from agora.debate.models import Intervention, InterventionKind
from agora.export.document import ExportInterventionOut
from agora.knowledge.models import Citation


def cite(chunk: str, marker: str | None = None) -> Citation:
  return Citation(
    document_id='doc-1',
    chunk_id=chunk,
    filename='pp.pdf',
    page=35,
    excerpt='Más centros de salud.',
    marker=marker,
  )


def turn(
  content: str, *citations: Citation, invalid: tuple[str, ...] = ()
) -> Intervention:
  return Intervention(
    id='i1',
    debate_id='d1',
    round_number=1,
    sequence=1,
    speaker_id='pp',
    kind=InterventionKind.REPLY,
    content=content,
    citations=citations,
    invalid_citation_markers=invalid,
  )


def exported(intervention: Intervention) -> ExportInterventionOut:
  return ExportInterventionOut.of_out(InterventionOut.of(intervention))


def test_rest_keeps_the_stored_marker_only() -> None:
  out = InterventionOut.of(turn('Uno [F1]. Dos [F2].', cite('c2', 'F2')))
  old = InterventionOut.of(turn('Uno [F1].', cite('c1')))

  assert out.citations[0].marker == 'F2'
  assert old.citations[0].marker is None


def test_a_stored_marker_is_kept() -> None:
  out = exported(turn('Lo digo [F2].', cite('c2', 'F2')))

  [citation] = out.citations
  assert (citation.marker, citation.marker_inferred) == ('F2', False)


def test_historical_markers_follow_the_first_appearance_order() -> None:
  content = 'Uno [F3]. Dos [F9]. Tres [F01, F3; F2].'
  out = exported(
    turn(content, cite('c3'), cite('c1'), cite('c2'), invalid=('[F9]',))
  )

  assert [(c.marker, c.marker_inferred) for c in out.citations] == [
    ('F3', True),
    ('F1', True),
    ('F2', True),
  ]
  # The spoken content is never altered.
  assert out.content == content


def test_a_citation_the_text_does_not_mark_has_no_marker() -> None:
  assert citation_markers('Sin marcas.', 2) == [None, None]
  out = exported(turn('Sin marcas.', cite('c1')))

  [citation] = out.citations
  assert (citation.marker, citation.marker_inferred) == (None, False)
