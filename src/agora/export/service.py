"""Assemble the export of one ended debate from persisted records.

Read-only: no LLM call, no write, never resumes the debate.
"""

from datetime import datetime

import aiosqlite

from agora.analytics.service import debate_analytics
from agora.api.analytics_schemas import DebateAnalyticsOut
from agora.api.queries import load_challenges, load_debate_detail
from agora.debate.errors import DebateNotFoundError
from agora.debate.models import DebateStatus
from agora.export.document import (
  DebateExport,
  build_export,
  cited_document_ids,
)
from agora.knowledge.models import Document
from agora.persistence.sqlite.analytics_repository import (
  SqliteAnalyticsRepository,
)
from agora.persistence.sqlite.debate_repository import SqliteDebateRepository
from agora.persistence.sqlite.document_repository import (
  SqliteDocumentRepository,
)

# D2: a debate ends when the moderator stops it (`stopped`; `finished`
# is legacy); a `failed` debate cannot resume either. Every other status
# is live or resumable.
EXPORTABLE_STATUSES = frozenset(
  {DebateStatus.STOPPED, DebateStatus.FINISHED, DebateStatus.FAILED}
)


class DebateNotExportableError(Exception):
  """The debate has not ended (see `EXPORTABLE_STATUSES`)."""


async def export_debate(
  conn: aiosqlite.Connection,
  debate_id: str,
  *,
  default_model: str,
  generated_at: datetime,
) -> DebateExport:
  """The export of `debate_id`; `DebateNotFoundError` when unknown,
  `DebateNotExportableError` when it has not ended. `default_model` is
  the debate model when its config names none."""
  detail = await load_debate_detail(conn, debate_id)
  if detail is None:
    raise DebateNotFoundError(debate_id)
  if detail.debate.status not in EXPORTABLE_STATUSES:
    raise DebateNotExportableError(debate_id)
  reader = SqliteAnalyticsRepository(conn)
  analytics = await debate_analytics(reader, debate_id)
  repository = SqliteDocumentRepository(conn)
  documents: dict[str, Document] = {}
  for document_id in cited_document_ids(detail):
    document = await repository.get(document_id)
    if document is not None:
      documents[document_id] = document
  return build_export(
    detail,
    challenges=await load_challenges(conn, debate_id),
    costs=DebateAnalyticsOut.of(analytics),
    records=await reader.cost_records(debate_id),
    documents=documents,
    debate_model=default_model,
    generated_at=generated_at,
    cited=await SqliteDebateRepository(conn).cited_sources(debate_id),
  )
