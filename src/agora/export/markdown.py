"""Human-readable Markdown rendering of a `DebateExport` (Spanish).

A pure function of the export document: no I/O, no LLM call.
"""

import re
from datetime import datetime

from agora.api.analytics_schemas import DebateAnalyticsOut, UsageOut
from agora.api.schemas import ExternalCitationOut
from agora.debate.models import MODERATOR_SPEAKER_ID
from agora.export.document import (
  DebateExport,
  ExportCitationOut,
  ExportInterventionOut,
  SourceOut,
)

KIND_LABELS = {
  'opening': 'apertura',
  'reply': 'réplica',
  'moderator': 'mensaje del moderador',
  'topic_change': 'cambio de tema',
}
DELETED = '(documento eliminado)'
NONE = '_Ninguno._'


def _time(value: datetime | None) -> str:
  return '—' if value is None else value.isoformat(timespec='seconds')


def _yes(value: bool) -> str:
  return 'sí' if value else 'no'


# Inline Markdown a stored text could form: links and images (`[`, `]`),
# inline HTML and autolinks (`<`, `>`), emphasis (`*`, `~`), code (`` ` ``)
# and table cells (`|`); `_` only where it can open or close emphasis.
_INLINE_MARKUP = re.compile(r'([\\`*\[\]<>|~]|(?<!\w)_|_(?!\w))')
# Block markers a text at the start of a list item could form.
_BLOCK_START = re.compile(r'^([#>+=-])')
_ORDERED_START = re.compile(r'^(\d+)([.)])')


def _flat(text: str) -> str:
  return ' '.join(text.split())


def _text(text: str) -> str:
  """Stored or external text shown as text: one line, Markdown escaped
  (still readable), so `[x](url)` from a web page never renders a link."""
  escaped = _INLINE_MARKUP.sub(r'\\\1', _flat(text))
  escaped = _BLOCK_START.sub(r'\\\1', escaped)
  return _ORDERED_START.sub(r'\1\\\2', escaped)


def _names(export: DebateExport) -> dict[str, str]:
  names = {MODERATOR_SPEAKER_ID: 'Moderador'}
  for party in export.parties:
    label = f'{party.spokesperson.display_name} ({party.name})'
    names[party.id] = label
    names[party.spokesperson.id] = label
  return names


def _source_name(filename: str, source: SourceOut | None) -> str:
  if source is not None and not source.available:
    return f'{_text(filename)} {DELETED}'
  return _text(filename)


def _citation(
  c: ExportCitationOut, sources: dict[str, SourceOut], position: int
) -> str:
  """`- [F2] file, p. 35 — «excerpt»`: the marker the turn used, so each
  claim's `[Fn]` in the text maps to its passage. Historical citations
  show an inferred marker, or `#<position>` when the text has none, and
  say so."""
  where = [_source_name(c.filename, sources.get(c.document_id))]
  if c.page is not None:
    where.append(f'p. {c.page}')
  if c.section:
    where.append(f'sección «{_text(c.section)}»')
  label = c.marker or f'#{position}'
  note = ''
  if c.marker is None:
    note = ' _(cita histórica sin marcador en el texto)_'
  elif c.marker_inferred:
    note = ' _(marcador deducido del orden de aparición)_'
  return f'- [{label}] {", ".join(where)} — «{_text(c.excerpt)}»{note}'


def _external(c: ExternalCitationOut) -> str:
  title = _text(c.title) if c.title else 'sin título'
  published = (
    c.published_date.isoformat() if c.published_date else 'desconocida'
  )
  return (
    f'- [{c.marker}] fuente externa: {title} ({_text(c.publisher)}), {c.url}'
    f' — publicada: {published}; recuperada: {_time(c.retrieved_at)}:'
    f' «{_text(c.excerpt)}»'
  )


def _intervention(
  index: int,
  item: ExportInterventionOut,
  names: dict[str, str],
  sources: dict[str, SourceOut],
) -> list[str]:
  speaker = names.get(item.speaker_id, item.speaker_id)
  kind = KIND_LABELS.get(item.kind, item.kind)
  if item.message_kind:
    kind = f'{kind}: {item.message_kind}'
  lines = [
    f'### {index}. {speaker} — {kind}',
    '',
    f'_Ronda {item.round_number} · {_time(item.created_at)}_',
  ]
  if item.addressed_to:
    to = ', '.join(names.get(a, a) for a in item.addressed_to)
    lines.append(f'_Dirigido a: {to}_')
  lines += ['', item.content.strip()]
  if item.citations:
    lines += ['', '**Citas:**', '']
    lines += [
      _citation(c, sources, n) for n, c in enumerate(item.citations, start=1)
    ]
  if item.external_citations:
    lines += ['', '**Fuentes externas citadas (no son documentos locales):**']
    lines += ['', *(_external(c) for c in item.external_citations)]
  if item.evidence_status:
    lines += ['', f'_Respaldo documental: {item.evidence_status}_']
  lines.append('')
  return lines


def _usage(costs: DebateAnalyticsOut) -> list[str]:
  usage, search = costs.usage, costs.search
  reported = usage.reported_cost_eur
  return [
    f'- Coste total: {costs.total_cost_eur} €',
    f'- Coste de los modelos de lenguaje: {usage.cost_eur} €',
    f'- Coste con uso notificado por el proveedor: '
    f'{"—" if reported is None else f"{reported} €"}',
    f'- Coste estimado: {usage.estimated_cost_eur} €',
    f'- Llamadas: {usage.calls} (sin uso notificado: '
    f'{usage.calls_without_reported_usage}; fallidas o canceladas: '
    f'{usage.failed_or_cancelled_calls})',
    f'- Tokens notificados: {usage.reported_input_tokens or 0} de entrada, '
    f'{usage.reported_output_tokens or 0} de salida',
    f'- Tokens estimados: {usage.estimated_input_tokens} de entrada, '
    f'{usage.estimated_output_tokens} de salida',
    f'- Búsquedas web: {search.requests} peticiones (fallidas o canceladas:'
    f' {search.failed_or_cancelled_requests}), coste {search.cost_eur} €',
  ]


def _table(header: str, rows: list[tuple[str, UsageOut]]) -> list[str]:
  if not rows:
    return [NONE, '']
  lines = [
    f'| {header} | Llamadas | Tokens de entrada | Tokens de salida | Coste |',
    '| --- | --- | --- | --- | --- |',
  ]
  for key, u in rows:
    tokens_in = (u.reported_input_tokens or 0) + u.estimated_input_tokens
    tokens_out = (u.reported_output_tokens or 0) + u.estimated_output_tokens
    lines.append(
      f'| {key} | {u.calls} | {tokens_in} | {tokens_out} | {u.cost_eur} € |'
    )
  return [*lines, '']


def render_markdown(export: DebateExport) -> str:
  """The export as a Markdown transcript with Spanish headings."""
  debate, config = export.debate, export.debate.config
  names = _names(export)
  sources = {s.document_id: s for s in export.sources}
  out = [
    f'# {_text(debate.title)}',
    '',
    f'> {export.disclaimer}',
    '',
    f'- **Pregunta inicial:** {_text(debate.question)}',
    f'- **Estado:** {debate.status}'
    + (f' ({debate.status_reason})' if debate.status_reason else ''),
    '',
    '## Configuración',
    '',
    f'- Modelo del debate: {export.debate_model}',
    f'- Palabras máximas por intervención: {config.max_words_per_intervention}',
    f'- Presupuesto máximo: {config.max_cost_eur} €',
    f'- Verificación de hechos: {_yes(config.fact_check_enabled)}',
    f'- Búsqueda web: {_yes(config.web_search_enabled)}',
    f'- Intervenciones recientes en memoria: '
    f'{config.memory_recent_interventions}',
    f'- Aperturas en paralelo: {_yes(config.parallel_openings)}',
    f'- Pausa tras cada intervención: '
    f'{_yes(config.pause_after_each_intervention)}',
    '',
    '## Partidos participantes',
    '',
  ]
  for party in export.parties:
    fictional = ' (ficticio)' if party.is_fictional else ''
    out.append(
      f'- **{party.name}** ({party.acronym}){fictional}: portavoz simulado '
      f'{party.spokesperson.display_name}'
    )
  out += ['', '## Modelos utilizados', '']
  if export.models:
    out += [
      '| Función | Modelo | Proveedor | Llamadas |',
      '| --- | --- | --- | --- |',
    ]
    out += [
      f'| {m.role} | {m.model} | {m.provider} | {m.calls} |'
      for m in export.models
    ]
  else:
    out.append(NONE)
  out += ['', '## Transcripción', '']
  for index, item in enumerate(export.timeline, start=1):
    out += _intervention(index, item, names, sources)
  out += ['## Retos y respuestas', '']
  for ch in export.challenges:
    source = names.get(ch.source_agent_id, ch.source_agent_id)
    target = names.get(ch.target_agent_id, ch.target_agent_id)
    answer = (
      f', respondido en {ch.resolved_by_intervention_id}'
      if ch.resolved_by_intervention_id
      else ''
    )
    out.append(
      f'- {_time(ch.created_at)} · ronda {ch.round_number}: {source} → '
      f'{target} ({ch.kind}, {ch.status}{answer})'
    )
  for q in export.directed_questions:
    target = names.get(q.target_party, q.target_party)
    out.append(
      f'- {_time(q.created_at)}: pregunta del moderador a {target} ({q.status})'
    )
  if not export.challenges and not export.directed_questions:
    out.append(NONE)
  out += ['', '## Verificación de hechos', '']
  if not export.verifications:
    out += [NONE, '']
  for v in export.verifications:
    model = f', modelo {v.model}' if v.model else ''
    out += [f'### Ronda {v.round_number}: {v.status}{model}', '']
    for f in v.findings:
      speaker = names.get(f.speaker_id, f.speaker_id)
      out.append(
        f'- [{f.ref}] {speaker}: «{_text(f.quote)}» → '
        f'{f.status or "sin veredicto"} (resolución: {f.resolution})'
      )
      if f.explanation:
        out.append(f'  - {_text(f.explanation)}')
      for e in f.evidence:
        name = _source_name(e.filename, sources.get(e.document_id))
        out.append(f'  - {e.relation}: {name}: «{_text(e.excerpt)}»')
      for ev in f.external_evidence:
        out.append(f'  - {ev.relation}: {_external(ev)[2:]}')
    out.append('')
  out += ['## Correcciones', '']
  out += [
    f'- [{c.ref}] {c.kind} por {names.get(c.speaker_id, c.speaker_id)} '
    f'en {c.intervention_id} ({_time(c.created_at)})'
    for c in export.corrections
  ] or [NONE]
  out += ['', '## Contradicciones sin resolver', '']
  out += [
    f'- [{c.ref}] ronda {c.round_number}, '
    f'{names.get(c.speaker_id, c.speaker_id)}: «{_text(c.quote)}»'
    for c in export.unresolved_contradictions
  ] or [NONE]
  out += ['', '## Fuentes', '']
  for s in export.sources:
    details = [
      f'{k}: {_text(str(v))}'
      for k, v in (
        ('título', s.source_title),
        ('versión', s.document_version),
        ('publicación', s.publication_date),
        ('vigencia', s.effective_date),
      )
      if v
    ]
    suffix = f' — {"; ".join(details)}' if details else ''
    out.append(f'- {_source_name(s.filename, s)}{suffix}')
  if not export.sources:
    out.append(NONE)
  if export.external_sources:
    out += ['', '## Fuentes externas', '']
    for x in export.external_sources:
      published = (
        x.published_date.isoformat() if x.published_date else ('desconocida')
      )
      title = _text(x.title) if x.title else 'sin título'
      out.append(
        f'- {title} ({_text(x.publisher)}), {x.url} — tipo: {x.source_kind};'
        f' publicada: {published}; recuperada: {_time(x.retrieved_at)}'
      )
  costs = export.costs
  out += ['', '## Uso de tokens y costes', '', *_usage(costs), '']
  out += ['### Por función', '']
  out += _table('Función', [(r.role, r) for r in costs.by_role])
  out += ['### Por partido', '']
  out += _table(
    'Partido', [(names.get(p.party_id, p.party_id), p) for p in costs.by_party]
  )
  out += ['### Por ronda', '']
  out += _table('Ronda', [(str(r.round_number), r) for r in costs.by_round])
  for b in export.budget_changes:
    out.append(
      f'- {_time(b.created_at)}: presupuesto de {b.previous_eur} € a '
      f'{b.new_eur} €'
    )
  stamps = export.timestamps
  out += [
    '',
    '## Marcas de tiempo',
    '',
    f'- Creado: {_time(stamps.created_at)}',
    f'- Primera ronda iniciada: {_time(stamps.first_round_started_at)}',
    f'- Última ronda terminada: {_time(stamps.last_round_ended_at)}',
    f'- Exportado: {_time(export.generated_at)}',
    '',
  ]
  return '\n'.join(out)
