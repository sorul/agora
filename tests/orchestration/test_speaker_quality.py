"""Phase 6.1 speaker quality: natural first-person prompts, epistemic
categories, direct answers, neutral queries, own-party gap detection and
debate progression (pending questions, already argued points)."""

from typing import Any

import pytest

from agora.debate.models import Intervention, InterventionKind
from agora.knowledge.models import Chunk, Citation, RetrievedPassage
from agora.orchestration.grounding import (
  MAX_QUERY_CHARS,
  MAX_WEB_QUERY_CHARS,
  build_retrieval_query,
  build_web_query,
  declares_missing_evidence,
  number_passages,
)
from agora.orchestration.prompts import (
  ChallengeNote,
  TurnContext,
  build_documentary_messages,
  challenge_excerpt,
  restatement_note,
)
from agora.orchestration.repetition import (
  EmbeddingCache,
  RepetitionConfig,
  TurnFacts,
  check_repetition,
)
from agora.personas.seed import load_personas

PERSONAS = load_personas()
PSOE, PP = PERSONAS[0], PERSONAS[1]
QUESTION = '¿Qué opináis de la privatización de la sanidad?'


def row(
  sequence: int,
  speaker: str,
  content: str,
  *,
  kind: InterventionKind = InterventionKind.REPLY,
  chunks: tuple[str, ...] = (),
) -> Intervention:
  return Intervention(
    id=f'i{sequence}',
    debate_id='d1',
    round_number=1,
    sequence=sequence,
    speaker_id=speaker,
    kind=kind,
    content=content,
    citations=tuple(
      Citation(
        document_id='doc',
        chunk_id=chunk,
        filename='programa.pdf',
        excerpt='extracto',
      )
      for chunk in chunks
    ),
  )


def evidence_of(*texts: str, party_id: str | None = None) -> Any:
  return number_passages(
    [
      RetrievedPassage(
        chunk=Chunk(
          chunk_id=f'doc-a:{n:04d}',
          document_id='doc-a',
          index=n,
          text=text,
          page=n + 1,
        ),
        score=0.9,
        filename='programa.pdf',
        party_id=party_id,
        source_type='party_program' if party_id else 'reference',
      )
      for n, text in enumerate(texts)
    ]
  )


def prompts(
  *,
  evidence: Any = (),
  turn: TurnContext | None = None,
  recent: tuple[Intervention, ...] = (),
) -> tuple[str, str]:
  system, user = build_documentary_messages(
    question=QUESTION,
    speaker=PSOE,
    participants=PERSONAS,
    recent=recent,
    turn=turn or TurnContext(round_number=1, is_opening=True),
    max_words=120,
    evidence=evidence,
  )
  return system.content, user.content


# S1: natural first-person voice, direct answers, no report format.


def test_the_speaker_talks_naturally_in_the_first_person() -> None:
  system, _ = prompts()

  assert 'primera persona' in system
  assert 'no como un analista' in system
  assert 'Responde primero, de forma directa' in system
  assert 'responde a los argumentos concretos' in system
  assert 'por qué defiendes' in system
  assert 'contrapartidas' in system
  assert 'sin títulos, listas numeradas, viñetas ni negritas' in system
  assert 'fórmulas de introducción o de despedida' in system
  assert 'reconoce la incertidumbre' in system


def test_retrieval_and_versions_stay_out_of_the_speech() -> None:
  system, _ = prompts()

  assert 'No hables de fragmentos' in system
  assert 'versiones ni fechas de publicación' in system
  assert 'indica qué versión o fecha citas en cada caso' not in system
  # Temporal integrity stays.
  assert 'programa electoral antiguo' in system
  assert 'posición actual' in system
  assert 'nunca inventes fechas ni versiones' in system


def test_the_old_documentary_report_phrasing_is_gone() -> None:
  system, user = prompts(evidence=evidence_of('Sanidad.', party_id=PP.party.id))
  _, nothing = prompts()

  for text in (system, user, nothing):
    assert 'No consta documentación de' not in text
    assert 'expón lo que consta en los documentos' not in text


def test_the_opening_answers_the_question_directly() -> None:
  _, user = prompts()

  assert 'apertura' in user
  assert 'responde directamente a la pregunta' in user


# S2: epistemic categories and argumentative freedom.


def test_epistemic_categories_stay_explicit() -> None:
  system, _ = prompts()

  assert '[F1]' in system
  assert 'interpretación razonada' in system
  assert 'a mi juicio' in system
  assert '[hipotético]' in system
  assert 'una sola vez' in system
  assert 'Nunca presentes una interpretación como un compromiso oficial' in (
    system
  )
  assert 'ideología' in system
  assert 'no significa que el partido no tenga posición' in system


def test_missing_documents_never_stop_the_argument() -> None:
  system, other_party = prompts(
    evidence=evidence_of('Sanidad.', party_id=PP.party.id)
  )
  _, own_party = prompts(
    evidence=evidence_of('Sanidad.', party_id=PSOE.party.id)
  )
  _, nothing = prompts()

  assert 'no te niegues a debatir' in system
  assert 'sin inventar compromisos' in system
  for user in (other_party, nothing):
    assert (
      f'Ningún fragmento de este turno es de @{PSOE.party.acronym}' in (user)
      or 'No dispones de evidencia documental' in user
    )
    assert 'perspectiva razonada' in user
    assert '[hipotético]' in user
  assert 'perspectiva razonada' not in own_party


# S1: the retrieval query answers the moderator's question.


def test_the_retrieval_query_includes_the_moderators_question() -> None:
  query = build_retrieval_query(
    'Sanidad',
    [row(1, 'pp', 'Turno del PP.')],
    moderator='¿Alquilaríais los quirófanos a aseguradoras?',
  )

  assert query == (
    'Sanidad\n¿Alquilaríais los quirófanos a aseguradoras?\nTurno del PP.'
  )


def test_the_retrieval_query_drops_markers_and_mentions() -> None:
  query = build_retrieval_query(
    'Sanidad',
    [
      row(
        1,
        'pp',
        'Según [F1] y [W2], @PSOE miente [hipotético] [sin verificar] '
        'sobre las listas [F1, F3].',
      )
    ],
  )

  assert query == 'Sanidad\nSegún y, miente sobre las listas.'


def test_the_retrieval_query_is_cut_on_a_word_boundary() -> None:
  long = build_retrieval_query('Sanidad', [row(1, 'pp', 'palabra ' * 400)])

  assert len(long) <= MAX_QUERY_CHARS
  assert long.endswith('palabra')


def test_a_moderator_message_equal_to_the_topic_is_not_repeated() -> None:
  assert build_retrieval_query('Sanidad', (), moderator=' Sanidad ') == (
    'Sanidad'
  )


# S5 (speaker side): neutral, evidence-seeking web query.


def test_the_web_query_drops_opinion_framing() -> None:
  query = build_web_query(
    'Tema',
    None,
    'Quiero saber vuestra opinion sobre la privatizacion de la salud.',
  )

  assert query == (
    'la privatizacion de la salud: datos oficiales, estudios y evaluaciones'
  )


@pytest.mark.parametrize(
  'text',
  [
    '¿Qué opináis de la privatización de la sanidad?',
    '¿Qué pensáis sobre la privatización de la sanidad?',
    '¿Cuál es vuestra postura sobre la privatización de la sanidad?',
    '¿Estáis a favor o en contra de la privatización de la sanidad?',
    '@PP, ¿qué os parece la privatización de la sanidad?',
  ],
)
def test_opinion_requests_become_the_same_neutral_query(text: str) -> None:
  assert build_web_query('Tema', text) == (
    'la privatización de la sanidad: datos oficiales, estudios y evaluaciones'
  )


def test_loaded_wording_is_not_searched() -> None:
  query = build_web_query(
    'Tema', '¿Encontráis algún estudio serio que avale la sanidad privada?'
  )

  assert 'avale' not in query
  assert 'serio' not in query
  assert 'sanidad privada' in query


def test_the_neutral_web_query_stays_bounded() -> None:
  query = build_web_query('palabra ' * 200, None)

  assert len(query) <= MAX_WEB_QUERY_CHARS
  assert query.endswith(': datos oficiales, estudios y evaluaciones')


# Gap detection: only own-party admissions trigger the web retry.


@pytest.mark.parametrize(
  'text',
  [
    'Nuestro programa no detalla ese punto, pero a mi juicio…',
    'Ese punto no lo detallamos en el programa. No figura en él.',
    'Reconozco que no tenemos datos propios sobre ello.',
    'A diferencia del PP, nosotros no contamos con estudios al respecto.',
  ],
)
def test_own_admissions_still_declare_missing_evidence(text: str) -> None:
  assert declares_missing_evidence(text)


@pytest.mark.parametrize(
  'text',
  [
    'El PP no aborda la financiación de las listas de espera [F2].',
    '@PP no menciona cuánto costaría su plan.',
    'Su programa no detalla de dónde saldría el dinero.',
    'Según el PSOE, no hay datos de ahorro: es falso [F1].',
    'La propuesta de Democracia 21 no especifica plazos.',
    'No consta documentación de @PP sobre ese punto.',
  ],
)
def test_statements_about_other_parties_are_not_a_gap(text: str) -> None:
  assert not declares_missing_evidence(text)


# S7: progression (pending questions with content, already argued).


def test_pending_challenges_carry_their_content() -> None:
  note = ChallengeNote(
    source=PP,
    kind='question',
    sequence=3,
    excerpt='¿Cómo financiaría usted las listas de espera?',
  )
  _, user = prompts(
    turn=TurnContext(round_number=1, is_opening=False, challenges=(note,))
  )

  assert 'Interpelaciones pendientes dirigidas a ti' in user
  assert (
    f'@{PP.party.acronym} (pregunta, intervención n.º 3): '
    '«¿Cómo financiaría usted las listas de espera?»'
  ) in user


def test_a_challenge_excerpt_is_the_sentence_that_mentions_the_target() -> None:
  text = (
    'Defendemos la sanidad pública. @PSOE, ¿cómo financiaría las listas '
    'de espera? El resto es propaganda.'
  )

  assert challenge_excerpt(text, 'PSOE') == (
    '@PSOE, ¿cómo financiaría las listas de espera?'
  )
  assert len(challenge_excerpt('x ' * 500 + '@PSOE', 'PSOE')) <= 200
  assert challenge_excerpt('Sin mención.', 'PSOE') == 'Sin mención.'


def test_replies_are_asked_to_move_the_debate_forward() -> None:
  _, reply = prompts(
    turn=TurnContext(round_number=2, is_opening=False),
    recent=(row(1, PP.party.id, 'Alquilemos quirófanos.'),),
  )
  _, opening = prompts()

  assert 'no repitas propuestas o argumentos ya expuestos' in reply
  assert 'aclararlos, rebatirlos o aportar evidencia nueva' in reply
  assert 'no repitas propuestas' not in opening


def test_already_argued_points_outside_the_window_are_listed() -> None:
  _, user = prompts(
    turn=TurnContext(
      round_number=2,
      is_opening=False,
      discussed=('n.º 1 @PP: Alquilemos los quirófanos libres.',),
    ),
  )

  assert 'Ya expuesto antes en este tema' in user
  assert '- n.º 1 @PP: Alquilemos los quirófanos libres.' in user


def test_a_restatement_note_names_the_other_party() -> None:
  note = restatement_note(4, 'PP', 2)

  assert 'n.º 4' in note and '@PP' in note and 'n.º 2' in note
  _, user = prompts(
    turn=TurnContext(round_number=2, is_opening=False, restated=(4, 'PP', 2)),
  )
  assert note in user


OPERATING = (
  'Proponemos alquilar las horas libres de los quirófanos públicos a las '
  'aseguradoras y reinvertir esos ingresos en reducir las listas de espera.'
)


async def _restated(
  turn: Intervention, transcript: list[Intervention]
) -> list[tuple[str, str]]:
  check = await check_repetition(
    TurnFacts(turn, transcript), RepetitionConfig(), EmbeddingCache(None)
  )
  assert check.flags == ()
  return [
    (r.counterpart_id, r.compared_intervention_id) for r in check.restated
  ]


async def test_restating_another_partys_proposal_is_detected() -> None:
  turn = row(3, 'psoe', OPERATING)

  found = await _restated(turn, [row(1, 'pp', OPERATING), row(2, 'psoe', 'x')])

  assert found == [('pp', 'i1')]


async def test_a_rebuttal_with_new_content_is_not_a_restatement() -> None:
  rebuttal = (
    OPERATING + ' Eso es lo que propone el PP, pero desvía recursos, '
    'crea dos velocidades de atención, alarga la espera de los pacientes '
    'sin seguro y nadie ha calculado qué ingresos reales generaría.'
  )

  assert (
    await _restated(row(2, 'psoe', rebuttal), [row(1, 'pp', OPERATING)]) == []
  )


async def test_a_restatement_with_new_evidence_is_not_flagged() -> None:
  turn = row(2, 'psoe', OPERATING, chunks=('doc:0002',))

  assert await _restated(turn, [row(1, 'pp', OPERATING)]) == []
