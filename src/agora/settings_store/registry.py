"""Whitelist of the settings the moderator may override from the UI.

Two groups, kept apart:

- `application`: fields of `agora.config.Settings` (env var
  `AGORA_<KEY>`). They are read when the application starts, so every
  one requires a restart (`requires_restart`).
- `debate_defaults`: fields of `agora.debate.models.DebateConfig` used
  as the defaults of new debates; they apply to the next creation.

Type, bounds and choices are never restated here: they come from the
pydantic field of the owning model (see `SettingDefinition.field`).
Credentials, paths, backends and anything secret-like never enter the
registry: `define` refuses secret-like keys.

The web search limits (section `search`) are registered; the provider
itself (`search_provider`) is a backend selector and stays `.env`-only,
like `llm_backend`, and its credential never enters the registry.

To extend it, add
the field to `Settings` (or `DebateConfig`) with its constraints and
append one `define(...)` call to `_APPLICATION` (or `_DEBATE_DEFAULTS`)
with a new or existing `section`.
"""

from dataclasses import dataclass
from enum import StrEnum

from pydantic.fields import FieldInfo

from agora.config import Settings
from agora.debate.models import DebateConfig

# New debates pause after each intervention so the moderator can read;
# `DebateConfig` itself defaults to off for stored configs.
NEW_DEBATE_PAUSE_AFTER_EACH_INTERVENTION = True

_SECRET_WORDS = ('key', 'secret', 'token', 'password', 'credential')


class SettingGroup(StrEnum):
  APPLICATION = 'application'
  DEBATE_DEFAULTS = 'debate_defaults'


@dataclass(frozen=True)
class SettingDefinition:
  """One overridable setting. `models` marks a model id chosen from the
  catalog (`agora.llm.catalog.available_profiles`)."""

  key: str
  group: SettingGroup
  section: str
  label: str
  description: str
  requires_restart: bool
  models: bool = False

  @property
  def field(self) -> FieldInfo:
    owner = Settings if self.group is SettingGroup.APPLICATION else DebateConfig
    return owner.model_fields[self.key]


def define(
  key: str,
  group: SettingGroup,
  section: str,
  label: str,
  description: str,
  *,
  models: bool = False,
) -> SettingDefinition:
  """A registry entry; refuses secret-like keys and unknown fields."""
  if any(word in key.lower() for word in _SECRET_WORDS):
    raise ValueError(f'secret-like setting key refused: {key}')
  definition = SettingDefinition(
    key=key,
    group=group,
    section=section,
    label=label,
    description=description,
    requires_restart=group is SettingGroup.APPLICATION,
    models=models,
  )
  definition.field  # noqa: B018 - raises KeyError for an unknown field
  return definition


_A = SettingGroup.APPLICATION
_D = SettingGroup.DEBATE_DEFAULTS

_APPLICATION = (
  define(
    'default_model',
    _A,
    'models',
    'Modelo por defecto de los debates',
    'Modelo de los portavoces cuando un debate nuevo no elige otro.',
    models=True,
  ),
  define(
    'fact_check_model',
    _A,
    'models',
    'Modelo del verificador',
    'Modelo del verificador de datos independiente. Vacío: el modelo del'
    ' debate.',
    models=True,
  ),
  define(
    'claim_extraction_model',
    _A,
    'models',
    'Modelo del extractor de afirmaciones',
    'Extrae las afirmaciones que se verifican. Vacío: el modelo del'
    ' verificador.',
    models=True,
  ),
  define(
    'coordinator_model',
    _A,
    'models',
    'Modelo del coordinador',
    'Elige el siguiente turno en caso de empate. Vacío: el modelo del debate.',
    models=True,
  ),
  define(
    'summary_model',
    _A,
    'models',
    'Modelo de los resúmenes de memoria',
    'Resume las intervenciones antiguas. Vacío: el modelo del debate.',
    models=True,
  ),
  define(
    'hybrid_coordination_enabled',
    _A,
    'coordinator',
    'Coordinación híbrida',
    'En un empate real, el modelo coordinador puede elegir quién habla;'
    ' cualquier fallo mantiene la elección determinista.',
  ),
  define(
    'coordinator_timeout_seconds',
    _A,
    'coordinator',
    'Tiempo máximo del coordinador (segundos)',
    'Límite de cada consulta al coordinador.',
  ),
  define(
    'coordinator_max_calls_per_round',
    _A,
    'coordinator',
    'Consultas al coordinador por ronda',
    'Máximo de consultas al modelo coordinador en una ronda.',
  ),
  define(
    'challenge_expiry_rounds',
    _A,
    'coordinator',
    'Caducidad de los desafíos (rondas)',
    'Un desafío pendiente caduca tras este número de rondas.',
  ),
  define(
    'max_pair_exchanges',
    _A,
    'coordinator',
    'Intercambios seguidos entre dos partidos',
    'Tras este número de respuestas seguidas entre los mismos dos'
    ' partidos, el coordinador deja de priorizarlas.',
  ),
  define(
    'memory_summary_batch',
    _A,
    'memory',
    'Intervenciones por resumen',
    'El resumen de memoria se actualiza cuando este número de turnos sale'
    ' de la memoria reciente.',
  ),
  define(
    'memory_summary_max_chars',
    _A,
    'memory',
    'Longitud máxima del resumen (caracteres)',
    'Tamaño máximo del resumen que se incluye en cada turno.',
  ),
  define(
    'memory_summary_timeout_seconds',
    _A,
    'memory',
    'Tiempo máximo del resumen (segundos)',
    'Límite de cada generación del resumen de memoria.',
  ),
  define(
    'repetition_detection_enabled',
    _A,
    'repetition',
    'Detección de repeticiones',
    'Marca las intervenciones que repiten un argumento anterior.',
  ),
  define(
    'repetition_similarity_threshold',
    _A,
    'repetition',
    'Umbral de similitud semántica',
    'Similitud de coseno a partir de la cual dos intervenciones se'
    ' consideran repetidas.',
  ),
  define(
    'repetition_ngram_threshold',
    _A,
    'repetition',
    'Umbral de coincidencia literal',
    'Coincidencia de trigramas de palabras (Jaccard) a partir de la cual'
    ' se marca una repetición.',
  ),
  define(
    'max_parallel_llm_calls',
    _A,
    'parallel',
    'Llamadas simultáneas al modelo',
    'Máximo de intervenciones de apertura generadas a la vez.',
  ),
  define(
    'retrieval_top_k',
    _A,
    'retrieval',
    'Pasajes recuperados por turno',
    'Número máximo de pasajes documentales que recibe cada intervención.',
  ),
  define(
    'retrieval_min_score',
    _A,
    'retrieval',
    'Puntuación mínima de relevancia',
    'Los pasajes por debajo de esta similitud se descartan. Depende del'
    ' modelo de embeddings.',
  ),
  define(
    'retrieval_max_context_chars',
    _A,
    'retrieval',
    'Contexto documental máximo (caracteres)',
    'Tamaño total de los pasajes incluidos en un turno.',
  ),
  define(
    'retrieval_own_party_share',
    _A,
    'retrieval',
    'Cuota de documentos propios',
    'Parte de los pasajes reservada a los documentos del partido que'
    ' habla (0 la desactiva).',
  ),
  define(
    'search_max_per_debate',
    _A,
    'search',
    'Búsquedas web por debate',
    'Máximo de búsquedas web lanzadas en un debate con la búsqueda web'
    ' activada.',
  ),
  define(
    'search_max_per_intervention',
    _A,
    'search',
    'Búsquedas web por intervención',
    'Máximo de búsquedas web para una misma intervención o afirmación.',
  ),
  define(
    'search_max_results',
    _A,
    'search',
    'Resultados por búsqueda',
    'Número máximo de fuentes externas que se conservan de cada búsqueda.',
  ),
  define(
    'search_max_excerpt_chars',
    _A,
    'search',
    'Longitud máxima del extracto (caracteres)',
    'Tamaño máximo del extracto de cada fuente externa.',
  ),
  define(
    'search_max_query_chars',
    _A,
    'search',
    'Longitud máxima de la consulta (caracteres)',
    'Solo se envía al proveedor una consulta de este tamaño como máximo.',
  ),
  define(
    'search_timeout_seconds',
    _A,
    'search',
    'Tiempo máximo de una búsqueda (segundos)',
    'Límite de cada petición al proveedor de búsqueda.',
  ),
  define(
    'search_max_retries',
    _A,
    'search',
    'Reintentos de una búsqueda',
    'Reintentos tras un fallo transitorio del proveedor de búsqueda.',
  ),
  define(
    'log_level',
    _A,
    'logging',
    'Nivel de registro',
    'Gravedad mínima de los mensajes que se registran.',
  ),
  define(
    'log_json_console',
    _A,
    'logging',
    'Consola en JSON',
    'Escribe los registros de la consola en formato JSON.',
  ),
)

_DEBATE_DEFAULTS = (
  define(
    'max_words_per_intervention',
    _D,
    'debate',
    'Palabras por intervención',
    'Límite de palabras de cada intervención. Si el modelo elegido no lo'
    ' admite, se usa el valor por defecto de ese modelo.',
  ),
  define(
    'max_cost_eur',
    _D,
    'debate',
    'Presupuesto (EUR)',
    'Gasto máximo estimado de cada debate nuevo.',
  ),
  define(
    'fact_check_enabled',
    _D,
    'debate',
    'Verificación de datos',
    'Verifica las afirmaciones de cada ronda con los documentos.',
  ),
  define(
    'memory_recent_interventions',
    _D,
    'debate',
    'Memoria reciente (intervenciones)',
    'Intervenciones recientes que cada portavoz recibe completas.',
  ),
  define(
    'memory_summary_enabled',
    _D,
    'debate',
    'Resúmenes de memoria',
    'Resume las intervenciones que salen de la memoria reciente.',
  ),
  define(
    'parallel_openings',
    _D,
    'debate',
    'Aperturas en paralelo',
    'Las intervenciones de apertura se generan a la vez.',
  ),
  define(
    'pause_after_each_intervention',
    _D,
    'debate',
    'Pausa tras cada intervención',
    'El debate se pausa después de cada intervención de un partido.',
  ),
)

REGISTRY: dict[str, SettingDefinition] = {
  d.key: d for d in (*_APPLICATION, *_DEBATE_DEFAULTS)
}
assert len(REGISTRY) == len(_APPLICATION) + len(_DEBATE_DEFAULTS)
