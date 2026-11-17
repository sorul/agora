import pytest

from agora.orchestration.word_limit import WordLimiter


def run(max_words: int, *deltas: str) -> tuple[list[str], WordLimiter]:
  limiter = WordLimiter(max_words)
  emitted = []
  for delta in deltas:
    emitted.append(limiter.feed(delta))
    if limiter.truncated:
      break
  return emitted, limiter


def test_exactly_the_limit_is_not_truncated() -> None:
  emitted, limiter = run(3, 'uno ', 'dos ', 'tres')

  assert ''.join(emitted) == limiter.text == 'uno dos tres'
  assert limiter.truncated is False


def test_trailing_and_leading_whitespace_is_never_emitted() -> None:
  emitted, limiter = run(3, '  uno ', 'dos\n\n', 'tres  ', '\n')

  assert ''.join(emitted) == limiter.text == 'uno dos\n\ntres'
  assert limiter.truncated is False


def test_over_the_limit_stops_at_the_word_boundary() -> None:
  emitted, limiter = run(3, 'uno ', 'dos ', 'tres ', 'cuatro ', 'cinco')

  assert ''.join(emitted) == limiter.text == 'uno dos tres'
  assert limiter.truncated is True
  # The caller stops consuming as soon as word N+1 starts.
  assert len(emitted) == 4
  assert limiter.feed('más') == ''


def test_deltas_that_split_words_never_split_the_last_word() -> None:
  emitted, limiter = run(2, 'Ho', 'la mun', 'do', ' cr', 'uel')

  assert ''.join(emitted) == limiter.text == 'Hola mundo'
  assert emitted == ['Ho', 'la mun', 'do', '']
  assert limiter.truncated is True


def test_a_delta_with_several_words_is_cut_inside() -> None:
  emitted, limiter = run(2, 'uno dos tres cuatro')

  assert emitted == ['uno dos']
  assert limiter.truncated is True


def test_spanish_punctuation_stays_attached_to_its_word() -> None:
  text = '¿Qué propone? ¡Nada! «Basta»… — dijo'
  emitted, limiter = run(4, text)

  assert limiter.text == '¿Qué propone? ¡Nada! «Basta»…'
  assert limiter.word_count == 4
  assert limiter.truncated is True
  assert ''.join(emitted) == limiter.text


def test_unicode_whitespace_separates_words() -> None:
  nbsp, em_space = chr(0x00A0), chr(0x2003)
  _, limiter = run(2, f'año{nbsp}niño{em_space}más')

  assert limiter.text == f'año{nbsp}niño'
  assert limiter.truncated is True


def test_rejects_a_non_positive_limit() -> None:
  with pytest.raises(ValueError):
    WordLimiter(0)
