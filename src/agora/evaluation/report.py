"""Human-readable Markdown report and read-only loading from SQLite."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agora.evaluation.checks import CallStats, DebateScore, Turn, score_debate


def load_debate(database: Path, debate_id: str) -> tuple[str, DebateScore]:
  """Score a stored debate. The database is opened read-only."""
  uri = f'file:{database}?mode=ro'
  with sqlite3.connect(uri, uri=True) as conn:
    row = conn.execute(
      'SELECT topic FROM debates WHERE id = ?', (debate_id,)
    ).fetchone()
    if row is None:
      raise LookupError(f'unknown debate {debate_id}')
    question = str(row[0])
    turns = [
      Turn(
        speaker=str(r[0]),
        content=str(r[1]),
        invalid_markers=_count_json_list(r[2]),
      )
      for r in conn.execute(
        'SELECT speaker_id, content, invalid_citation_markers'
        ' FROM interventions WHERE debate_id = ?'
        " AND kind IN ('opening', 'reply', 'closing')"
        ' ORDER BY sequence',
        (debate_id,),
      )
    ]
    columns = {r[1] for r in conn.execute('PRAGMA table_info(cost_records)')}
    reason = 'end_reason' if 'end_reason' in columns else 'accounting_status'
    outcomes: dict[str, int] = {}
    calls = tokens_in = tokens_out = 0
    for r in conn.execute(
      f'SELECT prompt_tokens, completion_tokens, {reason}'
      ' FROM cost_records WHERE debate_id = ?',
      (debate_id,),
    ):
      calls += 1
      tokens_in += int(r[0] or 0)
      tokens_out += int(r[1] or 0)
      key = str(r[2] or 'unknown')
      outcomes[key] = outcomes.get(key, 0) + 1
  stats = CallStats(calls, tokens_in, tokens_out, outcomes)
  return question, score_debate(question, turns, stats)


def _count_json_list(raw: object) -> int:
  text = str(raw or '').strip()
  if text in ('', '[]', 'None'):
    return 0
  return text.count(',') + 1


def render(title: str, question: str, score: DebateScore) -> str:
  """Markdown report of one debate's application-quality metrics."""
  lines = [
    f'# Quality evaluation — {title}',
    '',
    f'Question: «{question}»',
    '',
    'Evaluates the application, not the parties: no ranking, no',
    'credibility score. Proxies are labelled; depth and documentary',
    'fidelity still need the human checklist.',
    '',
    '| # | speaker | words | analyst phrases | headings | bullets |'
    ' markers | epistemic | question overlap | novelty | invalid |',
    '|---|---|---|---|---|---|---|---|---|---|---|',
  ]
  for n, t in enumerate(score.turns, 1):
    lines.append(
      f'| {n} | {t.speaker} | {t.words} | {t.analyst_phrases} |'
      f' {t.headings} | {t.bullets} | {t.markers} |'
      f' {t.epistemic_markers} | {t.question_overlap:.2f} |'
      f' {t.novelty:.2f} | {t.invalid_markers} |'
    )
  calls = score.calls
  outcomes = ', '.join(f'{k}: {v}' for k, v in sorted(calls.outcomes.items()))
  lines += [
    '',
    '## Summary',
    '',
    f'- Published turns: {score.published}',
    f'- Naturalness: {score.total("analyst_phrases")} analyst phrases,'
    f' {score.total("headings")} headings,'
    f' {score.total("bullets")} bullets',
    f'- Responsiveness (proxy): mean question-word overlap'
    f' {score.mean("question_overlap"):.2f}',
    f'- New information (proxy): mean trigram novelty'
    f' {score.mean("novelty"):.2f}',
    f'- Citation correctness: {score.total("invalid_markers")} invalid markers',
    f'- Token efficiency: {calls.input_tokens} input /'
    f' {calls.output_tokens} output tokens over {calls.calls} calls;'
    f' {score.input_tokens_per_turn:.0f} input tokens per published turn',
    f'- Operational reliability: {outcomes or "no calls"}',
  ]
  return '\n'.join(lines) + '\n'
