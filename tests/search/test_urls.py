"""URL validation of external search results (SSRF guard)."""

import pytest

from agora.search.urls import InvalidSourceUrlError, canonical_url, source_id


@pytest.mark.parametrize(
  'url',
  [
    'http://127.0.0.1/',
    'http://127.1/',
    'http://2130706433/',
    'http://0x7f.0x0.0x0.0x1/',
    'http://10.0.0.1/informe',
    'http://192.168.1.10/',
    'http://172.16.0.5/',
    'http://[::1]/',
    'http://[fd00::1]/',
    'http://[::ffff:127.0.0.1]/',
    'http://169.254.169.254/latest/meta-data/',
    'http://0.0.0.0/',
    'http://localhost/',
    'http://api.localhost/',
    'http://printer.local/',
    'http://wiki.internal/',
    'http://intranet/',
    'http://user:pass@example.com/',
    'http://user@example.com/',
    'file:///etc/passwd',
    'ftp://example.com/a.pdf',
    'javascript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    '//example.com/sin-esquema',
    'https://',
    'https://example.com/' + 'a' * 2100,
    'https://exa mple.com/',
  ],
)
def test_unsafe_urls_are_rejected(url: str) -> None:
  with pytest.raises(InvalidSourceUrlError):
    canonical_url(url)


def test_public_urls_are_canonicalized() -> None:
  assert canonical_url('HTTPS://WWW.INE.es:443/prensa/epa.htm#tabla') == (
    'https://www.ine.es/prensa/epa.htm'
  )
  assert canonical_url('http://boe.es') == 'http://boe.es/'
  assert canonical_url('https://example.com:8443/a?b=1') == (
    'https://example.com:8443/a?b=1'
  )


def test_source_id_is_a_stable_hash_of_the_canonical_url() -> None:
  first = source_id(canonical_url('https://www.ine.es/a#x'))
  second = source_id(canonical_url('HTTPS://www.INE.es/a'))

  assert first == second
  assert first.startswith('ext-')
  assert first != source_id(canonical_url('https://www.ine.es/b'))
