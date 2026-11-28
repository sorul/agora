"""Deterministic source classification and publisher names by domain.

The kind describes where a source comes from, never whether it is true:
an official publication is still a claim to be contrasted. Unknown
domains are `unknown`. Party publications are recognized only from the
party domains the caller passes (the party catalog has none today).
"""

from collections.abc import Mapping
from urllib.parse import urlsplit

from agora.search.models import SourceKind

# Most specific first: the first matching (domain, path prefix) wins.
_RULES: tuple[tuple[str, str, SourceKind], ...] = (
  ('boe.es', '', 'legislation'),
  ('eur-lex.europa.eu', '', 'legislation'),
  ('noticias.juridicas.com', '', 'legislation'),
  ('ine.es', '', 'official_statistics'),
  ('ec.europa.eu', '/eurostat', 'official_statistics'),
  ('oecd.org', '', 'official_statistics'),
  ('cis.es', '', 'official_statistics'),
  ('bde.es', '', 'official_statistics'),
  ('seg-social.es', '', 'official_statistics'),
  ('sepe.es', '', 'official_statistics'),
  ('gob.es', '', 'primary_source'),
  ('congreso.es', '', 'primary_source'),
  ('senado.es', '', 'primary_source'),
  ('europa.eu', '', 'primary_source'),
  ('europarl.europa.eu', '', 'primary_source'),
  ('elpais.com', '', 'journalism'),
  ('elmundo.es', '', 'journalism'),
  ('abc.es', '', 'journalism'),
  ('lavanguardia.com', '', 'journalism'),
  ('elconfidencial.com', '', 'journalism'),
  ('eldiario.es', '', 'journalism'),
  ('elperiodico.com', '', 'journalism'),
  ('larazon.es', '', 'journalism'),
  ('publico.es', '', 'journalism'),
  ('20minutos.es', '', 'journalism'),
  ('expansion.com', '', 'journalism'),
  ('rtve.es', '', 'journalism'),
  ('efe.com', '', 'journalism'),
  ('europapress.es', '', 'journalism'),
  ('newtral.es', '', 'journalism'),
  ('maldita.es', '', 'journalism'),
)
_OPINION_PATHS = ('/opinion', '/tribuna', '/columna', '/blog', '/editorial')
_OPINION_HOSTS = ('blog.', 'blogs.', 'opinion.')

_PUBLISHERS: dict[str, str] = {
  'boe.es': 'BOE',
  'ine.es': 'INE',
  'eur-lex.europa.eu': 'EUR-Lex',
  'ec.europa.eu': 'Comisión Europea',
  'europarl.europa.eu': 'Parlamento Europeo',
  'congreso.es': 'Congreso de los Diputados',
  'senado.es': 'Senado',
  'lamoncloa.gob.es': 'La Moncloa',
  'cis.es': 'CIS',
  'bde.es': 'Banco de España',
  'oecd.org': 'OCDE',
  'seg-social.es': 'Seguridad Social',
  'sepe.es': 'SEPE',
  'elpais.com': 'El País',
  'elmundo.es': 'El Mundo',
  'abc.es': 'ABC',
  'lavanguardia.com': 'La Vanguardia',
  'rtve.es': 'RTVE',
  'efe.com': 'EFE',
  'europapress.es': 'Europa Press',
}


def _matches(host: str, domain: str) -> bool:
  return host == domain or host.endswith(f'.{domain}')


def classify_source(
  url: str, party_domains: Mapping[str, str] | None = None
) -> SourceKind:
  """Kind of the source at `url` (already validated)."""
  parts = urlsplit(url)
  host = (parts.hostname or '').lower()
  path = parts.path.lower()
  for domain in party_domains or {}:
    if _matches(host, domain.lower()):
      return 'party_publication'
  if host.startswith(_OPINION_HOSTS) or path.startswith(_OPINION_PATHS):
    return 'opinion'
  for domain, prefix, kind in _RULES:
    if _matches(host, domain) and path.startswith(prefix):
      return kind
  return 'unknown'


def publisher_for(host: str, provided: str | None) -> str:
  """The provider's publisher name, else a known name of the domain,
  else the host without `www.`."""
  if provided and provided.strip():
    return provided.strip()
  host = host.lower().rstrip('.')
  for domain, name in sorted(
    _PUBLISHERS.items(), key=lambda item: -len(item[0])
  ):
    if _matches(host, domain):
      return name
  return host.removeprefix('www.')
