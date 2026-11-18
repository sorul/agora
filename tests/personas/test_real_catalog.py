import json

import aiosqlite
import pytest
from pydantic import ValidationError

from agora.persistence.sqlite.persona_repository import (
  SqlitePersonaRepository,
)
from agora.personas.seed import (
  load_personas,
  load_real_personas,
  parse_catalog,
  seed_personas,
)

EXPECTED = [
  ('psoe', 'PSOE', 'PSOE', '#E30613'),
  ('pp', 'PP', 'PP', '#0056A6'),
  ('podemos', 'Podemos', 'PODEMOS', '#6E2C91'),
  ('frente_amplio', 'Frente Amplio', 'FA', '#E75480'),
  ('vox', 'Vox', 'VOX', '#63BE21'),
  ('salf', 'SALF', 'SALF', '#795548'),
  ('democracia21', 'Democracia 21', 'D21', '#F4C430'),
]

# Words that would smuggle ideology or policy into a communication style.
IDEOLOGY_MARKERS = (
  'izquierda',
  'derecha',
  'progres',
  'conservador',
  'liberal',
  'socialis',
  'naciona',
  'patri',
  'feminis',
  'impuesto',
  'inmigra',
  'ideolog',
)


def test_real_catalog_has_the_seven_parties_in_order() -> None:
  personas = load_real_personas()

  assert [
    (p.party.id, p.party.name, p.party.acronym, p.party.color) for p in personas
  ] == EXPECTED
  assert [p.party.catalog_order for p in personas] == list(range(7))
  assert not any(p.party.is_fictional for p in personas)
  assert load_personas('real') == personas


def test_real_spokespeople_are_named_after_their_party() -> None:
  personas = load_real_personas()

  for persona in personas:
    spokesperson = persona.spokesperson
    assert spokesperson.id == f'portavoz-{persona.party.id}'
    assert spokesperson.id != persona.party.id
    assert spokesperson.party_id == persona.party.id
    assert spokesperson.display_name == persona.party.name
    assert spokesperson.model is None
    assert spokesperson.rhetorical_traits
  styles = [p.spokesperson.communication_style for p in personas]
  assert len(set(styles)) == len(styles)
  traits = [p.spokesperson.rhetorical_traits for p in personas]
  assert len(set(traits)) == len(traits)


def test_real_catalog_carries_no_ideology() -> None:
  for persona in load_real_personas():
    texts = [
      persona.party.description,
      persona.spokesperson.communication_style,
      *persona.spokesperson.rhetorical_traits,
    ]
    for text in texts:
      lowered = text.lower()
      assert not [m for m in IDEOLOGY_MARKERS if m in lowered], text
    assert persona.party.description in ('', 'Partido político español.')


def _catalog(*entries: tuple[str, str, str]) -> str:
  personas = [
    {
      'party': {
        'id': party_id,
        'name': party_id.upper(),
        'acronym': acronym,
        'color': '#112233',
        'is_fictional': False,
      },
      'spokesperson': {
        'id': spokesperson_id,
        'party_id': party_id,
        'display_name': party_id.upper(),
        'communication_style': f'Estilo {party_id}',
      },
    }
    for party_id, acronym, spokesperson_id in entries
  ]
  return json.dumps({'notice': 'Prueba.', 'personas': personas})


@pytest.mark.parametrize(
  'entries',
  [
    (('a', 'AA', 'sa'), ('a', 'BB', 'sb')),
    (('a', 'AA', 'sa'), ('b', 'AA', 'sb')),
    (('a', 'AA', 'sx'), ('b', 'BB', 'sx')),
  ],
  ids=['duplicate-id', 'duplicate-handle', 'duplicate-spokesperson'],
)
def test_catalog_rejects_duplicates(
  entries: tuple[tuple[str, str, str], ...],
) -> None:
  with pytest.raises(ValidationError, match='unique'):
    parse_catalog(_catalog(*entries))


def test_catalog_requires_colors_and_matching_spokespeople() -> None:
  data = json.loads(_catalog(('a', 'AA', 'sa'), ('b', 'BB', 'sb')))
  del data['personas'][0]['party']['color']
  with pytest.raises(ValidationError, match='color'):
    parse_catalog(json.dumps(data))

  data = json.loads(_catalog(('a', 'AA', 'sa'), ('b', 'BB', 'sb')))
  data['personas'][1]['spokesperson']['party_id'] = 'a'
  with pytest.raises(ValidationError, match='party'):
    parse_catalog(json.dumps(data))


def test_catalog_assigns_order_from_position() -> None:
  personas = parse_catalog(_catalog(('b', 'BB', 'sb'), ('a', 'AA', 'sa')))

  assert [(p.party.id, p.party.catalog_order) for p in personas] == [
    ('b', 0),
    ('a', 1),
  ]


async def test_seeding_real_keeps_existing_fictional_parties(
  conn: aiosqlite.Connection,
) -> None:
  repo = SqlitePersonaRepository(conn)

  assert await seed_personas(repo, 'fictional') == 4
  assert await seed_personas(repo, 'real') == 7
  assert await seed_personas(repo, 'real') == 7

  real = await repo.list_parties(is_fictional=False)
  fictional = await repo.list_parties(is_fictional=True)
  assert [p.id for p in real] == [e[0] for e in EXPECTED]
  assert [p.color for p in real] == [e[3] for e in EXPECTED]
  assert len(fictional) == 4
  assert len(await repo.list_parties()) == 11
