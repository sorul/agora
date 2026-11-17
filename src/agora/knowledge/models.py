"""Knowledge domain models."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from agora.shared.types import NonEmptyStr


class Citation(BaseModel):
  """A reference to a passage of a source document."""

  model_config = ConfigDict(frozen=True)

  document_id: NonEmptyStr
  source_path: NonEmptyStr
  page: Annotated[int, Field(ge=1)] | None = None
  section: str | None = None
  excerpt: str
