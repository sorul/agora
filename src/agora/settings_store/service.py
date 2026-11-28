"""Effective application settings: environment, stored overrides, defaults.

Precedence per entry of `REGISTRY`, highest first:

1. An explicit environment variable or `.env` value (any field the
   startup `Settings` received explicitly, `Settings.model_fields_set`)
   wins: the entry is `locked_by_env` and cannot be changed here. `.env`
   stays the only place for credentials and operator choices; nothing
   here ever writes it.
2. The moderator's stored override (`app_settings`, migration 26).
3. The built-in default of the pydantic field.

Application entries are read when the application starts: `load`
builds the running `Settings` once with the overrides applied, and a
later change is stored and reported as `pending_restart` until the next
start. Debate defaults are read on every debate creation, so they apply
at once.
"""

import logging
import types
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from functools import cache
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import annotated_types
from pydantic import TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from agora.billing.models import format_eur
from agora.config import Settings
from agora.llm.catalog import available_profiles, default_profile
from agora.persistence.sqlite.settings_repository import (
  SqliteSettingsRepository,
)
from agora.settings_store.registry import (
  NEW_DEBATE_PAUSE_AFTER_EACH_INTERVENTION,
  REGISTRY,
  SettingDefinition,
  SettingGroup,
)

logger = logging.getLogger(__name__)

UNKNOWN_SETTING = 'Ajuste desconocido.'
LOCKED_BY_ENV = (
  'Este ajuste está fijado por una variable de entorno (.env) y no se'
  ' puede cambiar aquí.'
)
INCOMPATIBLE = 'El valor no es compatible con el resto de la configuración.'
UNAVAILABLE_MODEL = 'El modelo seleccionado no está disponible.'
WORDS_OUT_OF_RANGE = (
  'Con {label}, las palabras por intervención deben estar entre'
  ' {min_words} y {max_words}.'
)
OVER_BUDGET_CAP = (
  'Debe ser menor o igual que el presupuesto máximo permitido ({cap} €).'
)
_MESSAGES = {
  'greater_than_equal': 'Debe ser mayor o igual que {ge}.',
  'greater_than': 'Debe ser mayor que {gt}.',
  'less_than_equal': 'Debe ser menor o igual que {le}.',
  'less_than': 'Debe ser menor que {lt}.',
  'int_parsing': 'Debe ser un número entero.',
  'int_type': 'Debe ser un número entero.',
  'int_from_float': 'Debe ser un número entero.',
  'float_parsing': 'Debe ser un número.',
  'float_type': 'Debe ser un número.',
  'decimal_parsing': 'Debe ser un número decimal.',
  'decimal_type': 'Debe ser un número decimal.',
  'bool_parsing': 'Debe ser verdadero o falso.',
  'bool_type': 'Debe ser verdadero o falso.',
  'literal_error': 'Debe ser uno de: {expected}.',
  'string_type': 'Debe ser un texto.',
}


class SettingSource(StrEnum):
  DEFAULT = 'default'
  OVERRIDE = 'override'
  ENV = 'env'


@dataclass(frozen=True)
class SettingError:
  key: str
  type: str
  msg: str


class SettingsValidationError(Exception):
  def __init__(self, errors: list[SettingError]) -> None:
    super().__init__(errors)
    self.errors = errors


class UnknownSettingError(Exception):
  pass


class LockedSettingError(Exception):
  pass


@dataclass(frozen=True)
class SettingEntry:
  """One registry entry as shown to the moderator; values are JSON."""

  definition: SettingDefinition
  type: str
  nullable: bool
  value: Any
  default: Any
  source: SettingSource
  pending_restart: bool
  bounds: dict[str, Any]
  choices: tuple[str, ...] | None

  @property
  def locked_by_env(self) -> bool:
    return self.source is SettingSource.ENV


class _Invalid(Exception):
  def __init__(self, type_: str, msg: str) -> None:
    super().__init__(msg)
    self.type = type_
    self.msg = msg


@cache
def _adapter(key: str) -> TypeAdapter[Any]:
  """Validates one value with the owning field's own type and bounds."""
  field = REGISTRY[key].field
  form: Any = Annotated[field.annotation, field]
  return TypeAdapter(form)


def _json(key: str, value: Any) -> Any:
  return _adapter(key).dump_python(value, mode='json')


def _spanish(error: ErrorDetails) -> str:
  template = _MESSAGES.get(error['type'])
  if template is None:
    return 'Valor no válido.'
  return template.format(**error.get('ctx', {}))


def _describe(
  definition: SettingDefinition,
) -> tuple[str, bool, dict[str, Any], tuple[str, ...] | None]:
  """Type name, nullability, bounds and literal choices of the field."""
  annotation = definition.field.annotation
  nullable = False
  if get_origin(annotation) in (Union, types.UnionType):
    args = [a for a in get_args(annotation) if a is not type(None)]
    nullable = len(args) < len(get_args(annotation))
    annotation = args[0]
  choices: tuple[str, ...] | None = None
  if get_origin(annotation) is Literal:
    type_name = 'choice'
    choices = tuple(str(a) for a in get_args(annotation))
  elif annotation is bool:
    type_name = 'boolean'
  elif annotation is int:
    type_name = 'integer'
  elif annotation is float:
    type_name = 'number'
  elif annotation is Decimal:
    type_name = 'decimal'
  else:
    type_name = 'model' if definition.models else 'string'
  bounds: dict[str, Any] = {}
  for item in definition.field.metadata:
    if isinstance(item, annotated_types.Ge):
      bounds['minimum'] = item.ge
    elif isinstance(item, annotated_types.Gt):
      bounds['exclusive_minimum'] = item.gt
    elif isinstance(item, annotated_types.Le):
      bounds['maximum'] = item.le
    elif isinstance(item, annotated_types.Lt):
      bounds['exclusive_maximum'] = item.lt
  return type_name, nullable, bounds, choices


def _model_ids(settings: Settings) -> tuple[str, ...]:
  return tuple(p.id for p in available_profiles(settings))


def _with(base: Settings, values: dict[str, Any]) -> Settings:
  """`base` with `values`, validated as a whole (cross-field checks
  included) without reading the environment again."""
  return Settings.model_validate({**base.model_dump(), **values})


def _locked(base: Settings) -> frozenset[str]:
  return frozenset(
    key
    for key in base.model_fields_set
    if key in REGISTRY and REGISTRY[key].group is SettingGroup.APPLICATION
  )


class SettingsStore:
  """The overridable settings of one running application.

  `settings` is the `Settings` the application started with (overrides
  applied). Writes are serialized by the caller (the API write lock).
  """

  def __init__(
    self,
    base: Settings,
    running: Settings,
    overrides: dict[str, Any],
    repository: SqliteSettingsRepository,
  ) -> None:
    self._base = base
    self._running = running
    self._overrides = overrides
    self._repository = repository
    self._locked = _locked(base)

  @classmethod
  async def load(
    cls, base: Settings, repository: SqliteSettingsRepository
  ) -> 'SettingsStore':
    """Read the stored overrides and build the running settings.

    Overrides that no longer validate (unknown key, now locked by the
    environment, out of bounds, unavailable model) are ignored, never
    fatal; so is a combination the cross-field checks refuse.
    """
    locked = _locked(base)
    overrides: dict[str, Any] = {}
    for key, raw in (await repository.load()).items():
      definition = REGISTRY.get(key)
      if definition is None or key in locked:
        continue
      try:
        overrides[key] = _validate(definition, raw, base)
      except _Invalid as error:
        logger.warning(
          'ignoring stored setting override',
          extra={'setting': key, 'reason': error.type},
        )
    application = {
      k: v
      for k, v in overrides.items()
      if REGISTRY[k].group is SettingGroup.APPLICATION
    }
    try:
      running = _with(base, application)
    except ValidationError:
      logger.warning('ignoring incompatible stored setting overrides')
      running = base
    return cls(base, running, overrides, repository)

  @property
  def settings(self) -> Settings:
    return self._running

  def override(self, key: str) -> Any | None:
    return self._overrides.get(key)

  def new_debate_defaults(self) -> dict[str, Any]:
    """`DebateConfig` values of a new debate unless it sets them."""
    return {
      key: self._overrides.get(key, self._builtin(definition))
      for key, definition in REGISTRY.items()
      if definition.group is SettingGroup.DEBATE_DEFAULTS
    }

  def entries(self) -> list[SettingEntry]:
    return [self._entry(d) for d in REGISTRY.values()]

  async def update(self, values: dict[str, Any]) -> None:
    """Validate every value, then store them all, or nothing."""
    errors: list[SettingError] = []
    accepted: dict[str, Any] = {}
    for key, raw in values.items():
      definition = REGISTRY.get(key)
      if definition is None:
        errors.append(SettingError(key, 'unknown_setting', UNKNOWN_SETTING))
      elif key in self._locked:
        errors.append(SettingError(key, 'locked_by_env', LOCKED_BY_ENV))
      else:
        try:
          accepted[key] = _validate(definition, raw, self._running)
          self._check_context(definition, accepted[key])
        except _Invalid as error:
          accepted.pop(key, None)
          errors.append(SettingError(key, error.type, error.msg))
    application = {
      k: v
      for k, v in accepted.items()
      if REGISTRY[k].group is SettingGroup.APPLICATION
    }
    if application:
      stored = {
        k: v
        for k, v in self._overrides.items()
        if REGISTRY[k].group is SettingGroup.APPLICATION
      }
      try:
        _with(self._base, {**stored, **application})
      except ValidationError:
        errors.extend(
          SettingError(k, 'value_error', INCOMPATIBLE) for k in application
        )
    if errors:
      raise SettingsValidationError(errors)
    await self._repository.save({k: _json(k, v) for k, v in accepted.items()})
    self._overrides.update(accepted)

  async def reset(self, key: str) -> None:
    """Drop the override of `key` (back to its built-in default)."""
    if key not in REGISTRY:
      raise UnknownSettingError(key)
    if key in self._locked:
      raise LockedSettingError(key)
    await self._repository.delete(key)
    self._overrides.pop(key, None)

  def _builtin(self, definition: SettingDefinition) -> Any:
    if definition.key == 'max_words_per_intervention':
      return default_profile(self._running).default_words
    if definition.key == 'pause_after_each_intervention':
      return NEW_DEBATE_PAUSE_AFTER_EACH_INTERVENTION
    return definition.field.default

  def _check_context(self, definition: SettingDefinition, value: Any) -> None:
    """Checks that depend on the running settings, beyond the field."""
    if definition.key == 'max_words_per_intervention':
      profile = default_profile(self._running)
      if not profile.allows_words(value):
        raise _Invalid(
          'value_error',
          WORDS_OUT_OF_RANGE.format(
            label=profile.label,
            min_words=profile.min_words,
            max_words=profile.max_words,
          ),
        )
    if (
      definition.key == 'max_cost_eur' and value > self._running.max_budget_eur
    ):
      raise _Invalid(
        'value_error',
        OVER_BUDGET_CAP.format(cap=format_eur(self._running.max_budget_eur)),
      )

  def _entry(self, definition: SettingDefinition) -> SettingEntry:
    key = definition.key
    type_name, nullable, bounds, choices = _describe(definition)
    if definition.models:
      choices = _model_ids(self._running)
    default = self._builtin(definition)
    pending = False
    if key in self._locked:
      source, value = SettingSource.ENV, getattr(self._base, key)
    elif key in self._overrides:
      source, value = SettingSource.OVERRIDE, self._overrides[key]
    else:
      source, value = SettingSource.DEFAULT, default
    if definition.requires_restart and source is not SettingSource.ENV:
      pending = value != getattr(self._running, key)
    return SettingEntry(
      definition=definition,
      type=type_name,
      nullable=nullable,
      value=_json(key, value),
      default=_json(key, default),
      source=source,
      pending_restart=pending,
      bounds=bounds,
      choices=choices,
    )


def _validate(
  definition: SettingDefinition, raw: Any, settings: Settings
) -> Any:
  """`raw` validated by the field itself (type, bounds, choices)."""
  try:
    value = _adapter(definition.key).validate_python(raw)
  except ValidationError as error:
    first = error.errors()[0]
    raise _Invalid(first['type'], _spanish(first)) from None
  if (
    definition.models
    and value is not None
    and value not in _model_ids(settings)
  ):
    raise _Invalid('value_error', UNAVAILABLE_MODEL)
  return value
