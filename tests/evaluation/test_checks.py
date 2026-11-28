"""Deterministic debate-quality checks (phase 6.1, S12)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from agora.evaluation.checks import CallStats, Turn, score_debate, score_turn
from agora.evaluation.report import load_debate, render

QUESTION = 'Quiero saber vuestra opinion sobre la privatizacion de la salud.'

# Excerpts of the real healthcare debate (2026-11-28) before phase 6.1.
ANALYST = (
  'Sobre la privatización de la salud: no consta documentación de PP sobre'
  ' este punto en los fragmentos aportados.\n\n**1. Certezas documentales'
  ' de @D21:**\nEn el programa de 2026 de @D21 (versión 1) [F1], conviene'
  ' analizar metódicamente la evidencia disponible.'
)
NATURAL = (
  'Defendemos una sanidad pública fuerte. Si quedan horas libres en los'
  ' quirófanos, las alquilamos y reinvertimos lo obtenido en reducir las'
  ' listas de espera [F1]. La privatización de la salud no es nuestro'
  ' modelo [hipotético].'
)


def test_analyst_phrasing_and_headings_are_counted() -> None:
  score = score_turn(Turn('pp', ANALYST), QUESTION, [])
  assert score.analyst_phrases == 5
  assert score.headings == 1
  assert score.markers == 1


def test_a_natural_turn_has_no_analyst_phrases_or_headings() -> None:
  score = score_turn(Turn('d21', NATURAL), QUESTION, [])
  assert score.analyst_phrases == 0
  assert score.headings == 0
  assert score.bullets == 0
  assert score.epistemic_markers == 1
  assert score.question_overlap == 1.0


def test_a_repeated_turn_has_low_novelty() -> None:
  first = Turn('pp', NATURAL)
  again = Turn('d21', NATURAL + ' Nada más.')
  scores = score_debate(QUESTION, [first, again], CallStats()).turns
  assert scores[0].novelty == 1.0
  assert scores[1].novelty < 0.2


def test_the_report_never_ranks_parties() -> None:
  score = score_debate(
    QUESTION,
    [Turn('pp', ANALYST), Turn('d21', NATURAL)],
    CallStats(3, 9000, 600, {'completed': 2, 'cancelled_web_search': 1}),
  )
  text = render('fixture', QUESTION, score).casefold()
  assert '3000 input tokens per published turn' not in text
  assert '4500 input tokens per published turn' in text
  for word in ('ranking:', 'winner', 'ganador', 'credibilidad'):
    assert word not in text


def _database(path: Path) -> Path:
  db = path / 'agora.db'
  with sqlite3.connect(db) as conn:
    conn.executescript(
      """
      CREATE TABLE debates (id TEXT, topic TEXT);
      CREATE TABLE interventions (
        debate_id TEXT, sequence INT, speaker_id TEXT, kind TEXT,
        content TEXT, invalid_citation_markers TEXT);
      CREATE TABLE cost_records (
        debate_id TEXT, prompt_tokens INT, completion_tokens INT,
        accounting_status TEXT);
      """
    )
    conn.execute("INSERT INTO debates VALUES ('d1', ?)", (QUESTION,))
    conn.executemany(
      'INSERT INTO interventions VALUES (?, ?, ?, ?, ?, ?)',
      [
        ('d1', 1, 'pp', 'opening', ANALYST, '[]'),
        ('d1', 2, 'mod', 'moderator', 'Continuad.', '[]'),
        ('d1', 3, 'd21', 'reply', NATURAL, '["[F9]"]'),
      ],
    )
    conn.executemany(
      'INSERT INTO cost_records VALUES (?, ?, ?, ?)',
      [('d1', 100, 10, 'actual'), ('d1', 50, 0, 'incomplete')],
    )
  return db


def test_a_stored_debate_is_scored_read_only(tmp_path: Path) -> None:
  db = _database(tmp_path)
  before = db.read_bytes()
  question, score = load_debate(db, 'd1')
  assert question == QUESTION
  assert [t.speaker for t in score.turns] == ['pp', 'd21']
  assert score.turns[1].invalid_markers == 1
  assert score.calls.outcomes == {'actual': 1, 'incomplete': 1}
  assert db.read_bytes() == before


def test_an_unknown_debate_is_reported(tmp_path: Path) -> None:
  with pytest.raises(LookupError):
    load_debate(_database(tmp_path), 'missing')
