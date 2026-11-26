"""URL validation of external results: an SSRF and private-network guard.

Agora never fetches result URLs (providers return excerpts), but the URLs
are stored, shown and may be opened by the moderator, so only public
`http`/`https` URLs are kept: no credentials in the URL, no IP literal
outside the global unicast range, no `localhost`, `.local`, internal or
single-label hostnames, no numeric or hex hostnames (`127.1`,
`2130706433`) and a bounded length.
"""

import hashlib
import ipaddress
import re
from urllib.parse import urlsplit, urlunsplit

MAX_URL_CHARS = 2048

_INTERNAL_SUFFIXES = (
  'localhost',
  'local',
  'internal',
  'intranet',
  'lan',
  'home',
  'corp',
  'localdomain',
  'home.arpa',
  'arpa',
  'onion',
)
_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')
_TLD = re.compile(r'(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})')
_DEFAULT_PORTS = {'http': 80, 'https': 443}


class InvalidSourceUrlError(ValueError):
  """The URL is not a public http(s) URL; the result is dropped."""


def canonical_url(url: str) -> str:
  """The canonical form of a public http(s) URL (lowercase scheme and
  host, no fragment, no default port), or `InvalidSourceUrlError`."""
  if len(url) > MAX_URL_CHARS:
    raise InvalidSourceUrlError('url too long')
  if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
    raise InvalidSourceUrlError('url with whitespace or control characters')
  try:
    parts = urlsplit(url)
    port = parts.port
  except ValueError as error:
    raise InvalidSourceUrlError('malformed url') from error
  scheme = parts.scheme.lower()
  if scheme not in _DEFAULT_PORTS:
    raise InvalidSourceUrlError('only http and https urls are allowed')
  if parts.username is not None or parts.password is not None:
    raise InvalidSourceUrlError('credentials in the url')
  host = (parts.hostname or '').rstrip('.')
  _check_host(host)
  netloc = host if ':' not in host else f'[{host}]'
  if port is not None and port != _DEFAULT_PORTS[scheme]:
    netloc = f'{netloc}:{port}'
  return urlunsplit((scheme, netloc, parts.path or '/', parts.query, ''))


def source_id(canonical: str) -> str:
  """Stable id of a source: a hash of its canonical URL."""
  digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
  return f'ext-{digest[:24]}'


def _check_host(host: str) -> None:
  if not host:
    raise InvalidSourceUrlError('missing host')
  try:
    address = ipaddress.ip_address(host)
  except ValueError:
    address = None
  if address is not None:
    mapped = getattr(address, 'ipv4_mapped', None)
    if not address.is_global or (mapped is not None and not mapped.is_global):
      raise InvalidSourceUrlError('non-public ip address')
    return
  labels = host.split('.')
  if len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels):
    raise InvalidSourceUrlError('internal or malformed hostname')
  if not _TLD.fullmatch(labels[-1]):
    raise InvalidSourceUrlError('numeric or malformed top-level domain')
  if any(
    host == suffix or host.endswith(f'.{suffix}')
    for suffix in _INTERNAL_SUFFIXES
  ):
    raise InvalidSourceUrlError('internal hostname')
