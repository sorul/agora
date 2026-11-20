"""Deterministic intents of `@ACRONYM` mentions (no LLM call)."""

import pytest

from agora.orchestration.coordinator import (
  InvalidMention,
  ParticipantRef,
  classify_mentions,
  parse_mentions,
)

PARTIES = (
  ParticipantRef(party_id='pp', acronym='PP'),
  ParticipantRef(party_id='psoe', acronym='PSOE'),
  ParticipantRef(party_id='vox', acronym='VOX'),
)


def kinds(text: str, speaker: str = 'pp') -> list[tuple[str, str]]:
  scan = classify_mentions(text, PARTIES, speaker)
  return [(i.party_id, i.kind) for i in scan.intents]


@pytest.mark.parametrize(
  ('text', 'kind'),
  [
    ('@PSOE se equivoca con esa cifra.', 'challenge'),
    ('¿Cómo lo financiaría @PSOE?', 'question'),
    ('Y usted, @PSOE, ¿qué propone', 'question'),
    ('Pido a @PSOE que lo aclare.', 'clarification'),
    ('@PSOE, aclárenos de dónde sale ese dato.', 'clarification'),
    ('Que @PSOE precise el calendario.', 'clarification'),
    ('Que @PSOE explique su plan, ¿puede?', 'clarification'),
    ('Pido la palabra para responder a @PSOE.', 'reply_request'),
    ('Solicito réplica a @PSOE.', 'reply_request'),
    ('QUIERO REPLICAR a @PSOE, ¿me permite?', 'reply_request'),
  ],
)
def test_the_sentence_of_a_mention_decides_its_intent(
  text: str, kind: str
) -> None:
  assert kinds(text) == [('psoe', kind)]


def test_each_mention_uses_its_own_sentence() -> None:
  text = 'Discrepo de @PSOE. ¿Y qué opina @VOX? Gracias.'

  assert kinds(text) == [('psoe', 'challenge'), ('vox', 'question')]


def test_repeats_take_the_first_intent_and_match_parse_mentions() -> None:
  text = '¿Lo sabe @PSOE? @VOX miente. @PSOE insiste en lo mismo.'
  scan = classify_mentions(text, PARTIES, 'pp')

  assert kinds(text) == [('psoe', 'question'), ('vox', 'challenge')]
  assert scan.addressed == parse_mentions(text, PARTIES, 'pp')


def test_unknown_and_self_mentions_are_invalid_and_never_addressed() -> None:
  scan = classify_mentions(
    '@PP y @ERC se equivocan; @PSOE también.', PARTIES, 'pp'
  )

  assert scan.addressed == ('psoe',)
  assert scan.invalid == (
    InvalidMention(acronym='PP', reason='self'),
    InvalidMention(acronym='ERC', reason='unknown'),
  )


def test_text_without_mentions_has_no_intents() -> None:
  scan = classify_mentions('Sin menciones. ¿Verdad?', PARTIES, 'pp')

  assert scan.intents == () and scan.invalid == ()
