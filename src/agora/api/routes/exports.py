"""`GET /api/debates/{id}/export`: Markdown or JSON download of an ended
debate (see `agora.export`), and `GET /api/debates/{id}/diagnostics/
export`: its operational diagnostics as JSON, for any status (see
`agora.observability.diagnostic_export`). Read-only: no LLM call, never
resumes."""

import json
import re
import unicodedata
from typing import Annotated, Literal

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Response, status

from agora.api.dependencies import get_app_settings, get_database, get_runner
from agora.config import Settings
from agora.debate.errors import DebateNotFoundError
from agora.export.markdown import render_markdown
from agora.export.service import DebateNotExportableError, export_debate
from agora.llm.catalog import default_profile
from agora.observability.diagnostic_export import build_diagnostic_export
from agora.orchestration.runner import DebateRunner
from agora.shared.types import utc_now

router = APIRouter(prefix='/api/debates', tags=['exports'])

DEBATE_NOT_FOUND = 'Debate no encontrado.'
EXPORT_NEEDS_END = 'El debate no ha terminado: detenlo antes de exportarlo.'
FILENAME_MAX_CHARS = 80
MEDIA_TYPES = {
  'markdown': 'text/markdown; charset=utf-8',
  'json': 'application/json',
}
EXTENSIONS = {'markdown': 'md', 'json': 'json'}


def export_filename(title: str, extension: str) -> str:
  """An ASCII slug of `title` (`debate` when nothing is left)."""
  ascii_title = (
    unicodedata.normalize('NFKD', title).encode('ascii', 'ignore').decode()
  )
  slug = re.sub(r'[^a-z0-9]+', '-', ascii_title.lower()).strip('-')
  slug = slug[:FILENAME_MAX_CHARS].rstrip('-') or 'debate'
  return f'{slug}.{extension}'


@router.get('/{debate_id}/export')
async def export_debate_file(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  settings: Annotated[Settings, Depends(get_app_settings)],
  runner: Annotated[DebateRunner, Depends(get_runner)],
  format: Literal['markdown', 'json'] = 'markdown',
) -> Response:
  """The debate as a download. Only ended debates (`stopped`, legacy
  `finished`, `failed`) export; live or resumable ones answer 409."""
  try:
    if runner.is_running(debate_id):
      raise DebateNotExportableError(debate_id)
    document = await export_debate(
      database,
      debate_id,
      default_model=default_profile(settings).id,
      generated_at=utc_now(),
    )
  except DebateNotFoundError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND) from None
  except DebateNotExportableError:
    raise HTTPException(status.HTTP_409_CONFLICT, EXPORT_NEEDS_END) from None
  body = (
    render_markdown(document)
    if format == 'markdown'
    else document.model_dump_json(indent=2)
  )
  filename = export_filename(document.debate.title, EXTENSIONS[format])
  return Response(
    content=body,
    media_type=MEDIA_TYPES[format],
    headers={'Content-Disposition': f'attachment; filename="{filename}"'},
  )


@router.get('/{debate_id}/diagnostics/export')
async def export_debate_diagnostics(
  debate_id: str,
  database: Annotated[aiosqlite.Connection, Depends(get_database)],
  settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
  """The debate's operational diagnostics as a JSON download (any
  status; no credentials, prompts, document or transcript text, nor
  model reasoning)."""
  try:
    document = await build_diagnostic_export(
      database,
      debate_id,
      default_model=default_profile(settings).id,
      generated_at=utc_now(),
    )
  except DebateNotFoundError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, DEBATE_NOT_FOUND) from None
  filename = export_filename(
    f'{document["debate"]["title"]} diagnostics', 'json'
  )
  return Response(
    content=json.dumps(document, ensure_ascii=False, indent=2),
    media_type=MEDIA_TYPES['json'],
    headers={'Content-Disposition': f'attachment; filename="{filename}"'},
  )
