from agora.orchestration.coordinator import ParticipantRef, parse_mentions

PARTICIPANTS = (
  ParticipantRef(party_id='pfn', acronym='PFN'),
  ParticipantRef(party_id='ufs', acronym='UFS'),
  ParticipantRef(party_id='mfc', acronym='MFC'),
)


def test_parses_known_acronyms_in_order_without_duplicates() -> None:
  text = 'Respondo a @UFS y a @MFC. Insisto, @UFS: ¿cómo?'

  assert parse_mentions(text, PARTICIPANTS, speaker_id='pfn') == (
    'ufs',
    'mfc',
  )


def test_excludes_self_and_unknown_acronyms() -> None:
  text = 'Yo, @PFN, pregunto a @XYZ y a @UFS.'

  assert parse_mentions(text, PARTICIPANTS, speaker_id='pfn') == ('ufs',)


def test_is_case_sensitive_and_needs_whole_tokens() -> None:
  text = '@ufs @Ufs correo@UFS @UFSX @UF'

  assert parse_mentions(text, PARTICIPANTS, speaker_id='pfn') == ()


def test_accepts_punctuation_around_mentions() -> None:
  text = '(@UFS), ¿@MFC?'

  assert parse_mentions(text, PARTICIPANTS, speaker_id='pfn') == (
    'ufs',
    'mfc',
  )
