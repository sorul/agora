"""Deterministic source classification and publisher names by domain.

The kind describes where a source comes from, never whether it is true:
an official publication is still a claim to be contrasted. Unknown
domains are `unknown`. Party publications are recognized only from the
party domains the caller passes (the party catalog has none today).

Besides the known domains, generic rules recognize public
administrations (`gov`, `gob`, `gouv` host labels, Spanish regional
governments) and academic sources (`edu` / `ac.<cc>` hosts, DOI
resolvers, PubMed, SciELO, journals, Spanish universities and public
research centers) as `primary_source`: the stored kinds are fixed by a
database constraint, so academic research shares that kind. Opinion is
recognized from the host (`blog.`), the path (`/opinion`) or a title
whose own segment says so (`Opinión: …`, `… | Tribuna | …`); a word in
running text (`la editorial Anagrama`) is not enough. Nothing here
looks at a source's political orientation.
"""

import re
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
# Public administrations and academic sources without a dedicated rule.
_PRIMARY_DOMAINS = (
  'who.int',
  'doi.org',
  'ncbi.nlm.nih.gov',
  'cochranelibrary.com',
  'thelancet.com',
  'bmj.com',
  'nejm.org',
  'jamanetwork.com',
  'nature.com',
  'sciencedirect.com',
  'springer.com',
  'wiley.com',
  'csic.es',
  'isciii.es',
  'ucm.es',
  'uam.es',
  'uc3m.es',
  'upm.es',
  'ub.edu',
  'uab.cat',
  'upf.edu',
  'uv.es',
  'upv.es',
  'us.es',
  'ugr.es',
  'usal.es',
  'unizar.es',
  'uniovi.es',
  'unican.es',
  'unav.edu',
  'ehu.eus',
  'uib.es',
  'juntadeandalucia.es',
  'gencat.cat',
  'comunidad.madrid',
  'madrid.org',
  'xunta.gal',
  'euskadi.eus',
  'gva.es',
  'jcyl.es',
  'castillalamancha.es',
  'aragon.es',
  'navarra.es',
  'carm.es',
  'gobiernodecanarias.org',
  'caib.es',
  'larioja.org',
  'asturias.es',
  'cantabria.es',
  'juntaex.es',
)
_PRIMARY_LABELS = frozenset({'gov', 'gob', 'gouv', 'edu', 'scielo'})
_OPINION_TITLE = re.compile(
  r'(?:^|[|:·\-\u2013\u2014]\s*)'
  r'(?:opini[oó]n|tribuna(?:\s+abierta)?|columna|editorial|'
  r'cartas?\s+al\s+director)'
  r'\s*(?:$|[|:·\-\u2013\u2014])',
  re.IGNORECASE,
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
  url: str,
  party_domains: Mapping[str, str] | None = None,
  *,
  title: str | None = None,
) -> SourceKind:
  """Kind of the source at `url` (already validated); `title` is the
  provider's title, used only to recognize opinion pieces."""
  parts = urlsplit(url)
  host = (parts.hostname or '').lower()
  path = parts.path.lower()
  for domain in party_domains or {}:
    if _matches(host, domain.lower()):
      return 'party_publication'
  if host.startswith(_OPINION_HOSTS) or path.startswith(_OPINION_PATHS):
    return 'opinion'
  if title and _OPINION_TITLE.search(title.strip()):
    return 'opinion'
  for domain, prefix, kind in _RULES:
    if _matches(host, domain) and path.startswith(prefix):
      return kind
  if _primary(host):
    return 'primary_source'
  return 'unknown'


def _primary(host: str) -> bool:
  """A public administration or academic host without its own rule."""
  if any(_matches(host, domain) for domain in _PRIMARY_DOMAINS):
    return True
  labels = host.split('.')
  if _PRIMARY_LABELS & set(labels):
    return True
  # `ox.ac.uk`: academic second-level domains of country codes.
  return len(labels) >= 3 and labels[-2] == 'ac' and len(labels[-1]) == 2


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
