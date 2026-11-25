"""Application settings and new-debate defaults (Phase 6 §9).

Only whitelisted, non-sensitive settings (`agora.settings_store`).
Precedence: environment / `.env` > stored override > built-in default;
entries set by the environment are read-only. `.env` is never written.
"""

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, status

from agora.api.dependencies import get_settings_store, get_write_lock
from agora.api.schemas import SettingsOut
from agora.settings_store.service import (
  LOCKED_BY_ENV,
  UNKNOWN_SETTING,
  LockedSettingError,
  SettingsStore,
  SettingsValidationError,
  UnknownSettingError,
)

router = APIRouter(prefix='/api/settings', tags=['settings'])


@router.get('')
async def get_settings(
  store: Annotated[SettingsStore, Depends(get_settings_store)],
) -> SettingsOut:
  return SettingsOut.of(store.entries())


@router.patch('')
async def update_settings(
  body: Annotated[dict[str, Any], Body()],
  store: Annotated[SettingsStore, Depends(get_settings_store)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
) -> SettingsOut:
  """Store overrides (`{key: value}`), all or none: unknown, secret,
  environment-locked or invalid keys answer `422` (Spanish `msg`)."""
  try:
    async with write_lock:
      await store.update(body)
  except SettingsValidationError as error:
    raise HTTPException(
      status.HTTP_422_UNPROCESSABLE_CONTENT,
      detail=[
        {'loc': ['body', e.key], 'msg': e.msg, 'type': e.type}
        for e in error.errors
      ],
    ) from None
  return SettingsOut.of(store.entries())


@router.delete('/{key}')
async def reset_setting(
  key: str,
  store: Annotated[SettingsStore, Depends(get_settings_store)],
  write_lock: Annotated[asyncio.Lock, Depends(get_write_lock)],
) -> SettingsOut:
  """Drop the override of `key`: `404` unknown, `409` set by the env."""
  try:
    async with write_lock:
      await store.reset(key)
  except UnknownSettingError:
    raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_SETTING) from None
  except LockedSettingError:
    raise HTTPException(status.HTTP_409_CONFLICT, LOCKED_BY_ENV) from None
  return SettingsOut.of(store.entries())
