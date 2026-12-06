"""The structured export of one ended debate (JSON, English identifiers).

Built only from the REST read models (`agora.api.queries`) and the
analytics read model (`agora.analytics`), so the export matches what the
moderator sees and costs match `GET /api/debates/{id}/analytics`.
Settings, environment values and provider credentials are never read
into the export: the debate's `config` is its stored `DebateConfig`.

Web search debates: external sources are never mixed with the local
documents of `sources`. Each timeline item keeps its `external_citations`
and each finding its `external_evidence` (origin `external`), and
`external_sources` lists every external source cited or used, first use
first, with its URL, publisher, publication date and retrieval time as
stored when first retrieved.

Claims map to sources through the markers of each timeline item: every
local citation carries the `marker` (`F<n>`) its `content` uses
(inferred from the content for historical rows stored without one,
flagged `marker_inferred`, `None` when the content does not say) and
every external citation its `marker` (`W<n>`). Markers
are per intervention, so `external_sources` (one entry per source,
possibly cited as different markers in different turns) has none.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agora.analytics.service import group_usage
from agora.api.analytics_schemas import DebateAnalyticsOut
from agora.api.schemas import (
  BudgetChangeOut,
  ChallengeOut,
  CitationOut,
  DebateDetailOut,
  DebateOut,
  DirectedQuestionOut,
  ExternalCitationOut,
  InterventionOut,
  PartyOut,
  RepetitionFlagOut,
  RoundOut,
  RoundVerificationOut,
  citation_markers,
)
from agora.billing.models import CostRecord
from agora.debate.models import CitedSource
from agora.knowledge.models import Document
from agora.observability.llm import provider_of

SCHEMA_VERSION: Literal[1] = 1

# Wording of the frontend `DebateNotice` (every debate is documentary).
DISCLAIMER = (
  'Portavoces simulados: sus intervenciones no son posiciones oficiales '
  'de los partidos. Las intervenciones citan documentos locales '
  'indexados. Las afirmaciones marcadas como [sin verificar] no tienen '
  'respaldo documental.'
)
FACT_CHECK = (
  'Tras cada ronda, un verificador independiente evalúa las afirmaciones '
  'solo con esos documentos.'
)
NO_FACT_CHECK = (
  'No se ha realizado una verificación independiente de los hechos.'
)
WEB_SEARCH = (
  'Este debate permitió búsquedas web: las fuentes externas se marcan '
  'como externas, con su fecha de recuperación, y son datos no '
  'verificados; ningún extracto basta por sí solo como prueba.'
)
WEB_FACT_CHECK = (
  'Tras cada ronda, un verificador independiente evalúa las afirmaciones '
  'con esos documentos y, cuando hace falta, con fuentes externas que '
  'busca por su cuenta.'
)


class _Out(BaseModel):
  model_config = ConfigDict(frozen=True)


class ModelUseOut(_Out):
  """A model a role (call `purpose`) actually called, from the ledger."""

  role: str
  model: str
  provider: str
  calls: int


class SourceOut(_Out):
  """A document the debate cited or a verdict relied on.

  `filename` comes from the persisted citation / evidence rows, so it
  survives the document's removal (`available` `False`). The other
  metadata is the document's current one while it exists; once it is
  removed, what the citations snapshotted when written (`source_title`,
  `effective_date`, `publication_date`, `document_version`) and what a
  verification evidence row snapshotted (`publication_date`,
  `document_version`, `party_id`) remain."""

  document_id: str
  filename: str
  available: bool
  party_id: str | None = None
  source_title: str | None = None
  document_version: str | None = None
  publication_date: date | None = None
  effective_date: date | None = None


class ExternalSourceOut(_Out):
  """An external web source cited by an intervention or used by a
  verdict (origin `external`), as stored when first retrieved."""

  source_id: str
  url: str
  title: str | None
  publisher: str
  published_date: date | None
  retrieved_at: datetime
  source_kind: str
  origin: Literal['external'] = 'external'


class CorrectionOut(_Out):
  """A contradicted claim a later intervention corrects or acknowledges."""

  intervention_id: str
  speaker_id: str
  claim_id: str
  ref: str
  kind: str
  created_at: datetime


class ContradictionOut(_Out):
  """A contradicted claim still not corrected (round verified)."""

  claim_id: str
  ref: str
  round_number: int
  intervention_id: str
  speaker_id: str
  quote: str
  explanation: str | None
  resolution: str


class ExportCitationOut(CitationOut):
  """A local citation with its marker: stored, or inferred for rows
  stored before migration 30 (`marker_inferred`)."""

  marker_inferred: bool = False


class ExportInterventionOut(InterventionOut):
  citations: list[ExportCitationOut]  # type: ignore[assignment]

  @classmethod
  def of_out(cls, item: InterventionOut) -> 'ExportInterventionOut':
    inferred = citation_markers(
      item.content, len(item.citations), item.invalid_citation_markers
    )
    citations = [
      ExportCitationOut(**c.model_dump())
      if c.marker
      else ExportCitationOut(
        **{**c.model_dump(), 'marker': guess},
        marker_inferred=guess is not None,
      )
      for c, guess in zip(item.citations, inferred, strict=True)
    ]
    return cls.model_validate({**item.model_dump(), 'citations': citations})


# `InterventionOut` refers to `RepetitionFlagOut` by name.
ExportInterventionOut.model_rebuild(
  _types_namespace={'RepetitionFlagOut': RepetitionFlagOut}
)


class TimestampsOut(_Out):
  created_at: datetime
  first_round_started_at: datetime | None
  last_round_ended_at: datetime | None


class DebateExport(_Out):
  """`GET /api/debates/{id}/export?format=json`; `timeline` holds every
  intervention (party, moderator message, topic change) in debate
  order."""

  schema_version: Literal[1] = SCHEMA_VERSION
  generated_at: datetime
  disclaimer: str
  debate: DebateOut
  debate_model: str
  parties: list[PartyOut]
  models: list[ModelUseOut]
  rounds: list[RoundOut]
  timeline: list[ExportInterventionOut]
  challenges: list[ChallengeOut]
  directed_questions: list[DirectedQuestionOut]
  budget_changes: list[BudgetChangeOut]
  verifications: list[RoundVerificationOut]
  corrections: list[CorrectionOut]
  unresolved_contradictions: list[ContradictionOut]
  sources: list[SourceOut]
  external_sources: list[ExternalSourceOut] = []
  costs: DebateAnalyticsOut
  timestamps: TimestampsOut


def disclaimer(fact_check_enabled: bool, web_search: bool = False) -> str:
  if not web_search:
    check = FACT_CHECK if fact_check_enabled else NO_FACT_CHECK
    return f'{DISCLAIMER} {check}'
  check = WEB_FACT_CHECK if fact_check_enabled else NO_FACT_CHECK
  return f'{DISCLAIMER} {WEB_SEARCH} {check}'


def external_sources(detail: DebateDetailOut) -> list[ExternalSourceOut]:
  """Every external source cited or used as evidence, first use first."""
  used: list[ExternalCitationOut] = [
    c for i in detail.interventions for c in i.external_citations
  ]
  used += [
    e
    for v in detail.verifications
    for f in v.findings
    for e in f.external_evidence
  ]
  found: dict[str, ExternalSourceOut] = {}
  for c in used:
    found.setdefault(
      c.source_id,
      ExternalSourceOut.model_validate(
        c.model_dump(exclude={'marker', 'excerpt', 'relation'})
      ),
    )
  return list(found.values())


def model_uses(records: Iterable[CostRecord]) -> list[ModelUseOut]:
  """Models per role, sorted by role then model."""
  rows = list(records)
  return [
    ModelUseOut(
      role=role.key,
      model=model.key,
      provider=provider_of(model.key),
      calls=model.usage.calls,
    )
    for role in group_usage(rows, lambda r: r.purpose)
    for model in group_usage(
      (r for r in rows if r.purpose == role.key), lambda r: r.model
    )
  ]


def _corrections(timeline: Sequence[InterventionOut]) -> list[CorrectionOut]:
  return [
    CorrectionOut(
      intervention_id=i.id,
      speaker_id=i.speaker_id,
      claim_id=c.claim_id,
      ref=c.ref,
      kind=c.kind,
      created_at=i.created_at,
    )
    for i in timeline
    for c in i.corrections
  ]


def _contradictions(
  verifications: list[RoundVerificationOut],
) -> list[ContradictionOut]:
  # Same rule as the pending contradictions (see VerificationFindingOut).
  return [
    ContradictionOut(
      claim_id=f.claim_id,
      ref=f.ref,
      round_number=f.round_number,
      intervention_id=f.intervention_id,
      speaker_id=f.speaker_id,
      quote=f.quote,
      explanation=f.explanation,
      resolution=f.resolution,
    )
    for v in verifications
    if v.status == 'completed'
    for f in v.findings
    if f.status == 'contradicted' and f.resolution != 'corrected'
  ]


def cited_document_ids(detail: DebateDetailOut) -> list[str]:
  """Every document id cited or used as evidence, first use first."""
  ids = [c.document_id for i in detail.interventions for c in i.citations]
  ids += [
    e.document_id
    for v in detail.verifications
    for f in v.findings
    for e in f.evidence
  ]
  return list(dict.fromkeys(ids))


def _sources(
  detail: DebateDetailOut,
  documents: Mapping[str, Document],
  cited: Mapping[str, CitedSource],
) -> list[SourceOut]:
  persisted: dict[str, SourceOut] = {}
  for item in detail.interventions:
    for c in item.citations:
      snapshot = cited.get(c.document_id)
      persisted.setdefault(
        c.document_id,
        SourceOut(
          document_id=c.document_id,
          filename=c.filename,
          available=False,
          **(
            {}
            if snapshot is None
            else snapshot.model_dump(exclude={'document_id'})
          ),
        ),
      )
  for v in detail.verifications:
    for f in v.findings:
      for e in f.evidence:
        known = persisted.get(e.document_id)
        persisted[e.document_id] = SourceOut(
          document_id=e.document_id,
          filename=e.filename,
          available=False,
          party_id=(known and known.party_id) or e.party_id,
          source_title=known.source_title if known else None,
          effective_date=known.effective_date if known else None,
          document_version=(known and known.document_version)
          or e.document_version,
          publication_date=(known and known.publication_date)
          or e.publication_date,
        )
  sources = []
  for document_id in cited_document_ids(detail):
    document = documents.get(document_id)
    source = persisted[document_id]
    if document is not None:
      source = SourceOut(
        document_id=document_id,
        filename=source.filename,
        available=True,
        party_id=document.party_id,
        source_title=document.source_title,
        document_version=document.document_version,
        publication_date=document.publication_date,
        effective_date=document.effective_date,
      )
    sources.append(source)
  return sources


def build_export(
  detail: DebateDetailOut,
  *,
  challenges: list[ChallengeOut],
  costs: DebateAnalyticsOut,
  records: Iterable[CostRecord],
  documents: Mapping[str, Document],
  debate_model: str,
  generated_at: datetime,
  cited: Mapping[str, CitedSource] | None = None,
) -> DebateExport:
  """The export of `detail`; `documents` are the cited documents that
  still exist (by id), `cited` the metadata the citations snapshotted
  (by document id)."""
  timeline = [
    ExportInterventionOut.of_out(i)
    for i in sorted(detail.interventions, key=lambda i: i.sequence)
  ]
  rounds = detail.rounds
  ended = [r.ended_at for r in rounds if r.ended_at is not None]
  return DebateExport(
    generated_at=generated_at,
    disclaimer=disclaimer(
      detail.debate.config.fact_check_enabled,
      detail.debate.config.web_search_enabled,
    ),
    debate=detail.debate,
    debate_model=detail.debate.config.model or debate_model,
    parties=detail.participants,
    models=model_uses(records),
    rounds=rounds,
    timeline=timeline,
    challenges=challenges,
    directed_questions=detail.directed_questions,
    budget_changes=detail.budget_changes,
    verifications=detail.verifications,
    corrections=_corrections(timeline),
    unresolved_contradictions=_contradictions(detail.verifications),
    sources=_sources(detail, documents, cited or {}),
    external_sources=external_sources(detail),
    costs=costs,
    timestamps=TimestampsOut(
      created_at=detail.debate.created_at,
      first_round_started_at=min((r.started_at for r in rounds), default=None),
      last_round_ended_at=max(ended, default=None),
    ),
  )
