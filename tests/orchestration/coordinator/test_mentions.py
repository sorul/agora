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


REAL = (
  ParticipantRef(party_id='psoe', acronym='PSOE'),
  ParticipantRef(party_id='pp', acronym='PP'),
  ParticipantRef(party_id='podemos', acronym='PODEMOS'),
  ParticipantRef(party_id='frente_amplio', acronym='FA'),
  ParticipantRef(party_id='vox', acronym='VOX'),
  ParticipantRef(party_id='salf', acronym='SALF'),
  ParticipantRef(party_id='democracia21', acronym='D21'),
)


def test_parses_every_real_handle() -> None:
  text = '@PP, @PODEMOS; @FA. @VOX, ¿@SALF? (@D21) y @PSOE'

  assert parse_mentions(text, REAL, speaker_id='nobody') == (
    'pp',
    'podemos',
    'frente_amplio',
    'vox',
    'salf',
    'democracia21',
    'psoe',
  )


def test_similar_real_handles_do_not_collide() -> None:
  assert parse_mentions('@PODEMOS', REAL, speaker_id='x') == ('podemos',)
  assert parse_mentions('@PSOE', REAL, speaker_id='x') == ('psoe',)
  assert parse_mentions('@PP', REAL, speaker_id='x') == ('pp',)
  assert parse_mentions('@PPSOE @PPP @D2 @D211 @FAX', REAL, 'x') == ()


def test_real_handles_ignore_emails_words_and_lowercase() -> None:
  text = 'info@PP.es correo@D21 @pp @Vox @d21 PSOE@ @@VOX @D21x'

  assert parse_mentions(text, REAL, speaker_id='x') == ()
