"""Deterministic memory-summarizer responder for the `fake` backend.

Answers `summary` requests (see `orchestration.summary`) by reading the
prompt: the previous summary's JSON and the new batch lines
(`- id=<id> @<SIGLAS> (…)` followed by the quoted text). The `mode`
selects the answer, so tests can drive every validation path:

- `valid` (default): the previous items plus one `opinion` item per new
  turn (a short excerpt, referencing that turn), the last
  `ITEMS_PER_PARTY` per party, and one disagreement between the first
  two parties of the batch;
- `invented_ref`: `valid` plus an item referencing an unknown id;
- `over_documented`: `valid` with every item labelled `documented`;
- `malformed`: text that is not JSON;
- `empty`: valid JSON without any item;
- `oversize`: `valid` with very long texts in every list, beyond the
  default limit even after a trim.

Never makes a network call.
"""

import json
import re
from typing import Any, Literal

from agora.llm.ports import LLMRequest

SUMMARY_PURPOSE = 'summary'
ITEMS_PER_PARTY = 3
SummaryMode = Literal[
  'valid', 'invented_ref', 'over_documented', 'malformed', 'empty', 'oversize'
]

_TURN = re.compile(
  r'^- id=(?P<id>\S+) @(?P<acr>\S+) \(.*\)\n  «(?P<text>.*)»$', re.M
)
_PREVIOUS = 'Resumen previo (JSON; {} si no hay):\n'


class FakeSummaryResponder:
  """Callable `Responder` for `summary` requests."""

  def __init__(self, mode: SummaryMode = 'valid') -> None:
    self.mode: SummaryMode = mode

  def __call__(self, request: LLMRequest) -> str:
    if self.mode == 'malformed':
      return 'Resumen: todos discrepan.'
    if self.mode == 'empty':
      return json.dumps({'positions': []})
    prompt = request.messages[-1].content
    previous = _previous(prompt)
    positions: dict[str, list[dict[str, Any]]] = {}
    for position in previous.get('positions', []):
      positions[position['party']] = list(position.get('items', []))
    batch = [m.groupdict() for m in _TURN.finditer(prompt)]
    for turn in batch:
      words = turn['text'].split()
      text = ' '.join(words[:12]) or 'Intervención sin texto.'
      if self.mode == 'oversize':
        text = 'argumento ' * 300
      positions.setdefault(turn['acr'], []).append(
        {
          'text': text,
          'intervention_ids': [turn['id']],
          'category': 'opinion',
        }
      )
    data: dict[str, Any] = {
      'positions': [
        {'party': party, 'items': items[-ITEMS_PER_PARTY:]}
        for party, items in positions.items()
      ],
      'agreements': [],
      'disagreements': _disagreement(batch),
      'open_questions': [],
    }
    if self.mode == 'oversize' and batch:
      long = {
        'text': 'argumento ' * 300,
        'intervention_ids': [batch[0]['id']],
        'category': 'opinion',
      }
      data['agreements'] = [long] * 6
      data['disagreements'] = [long] * 6
      data['open_questions'] = [
        {'text': long['text'], 'intervention_ids': long['intervention_ids']}
      ] * 6
    if self.mode == 'over_documented':
      for position in data['positions']:
        for item in position['items']:
          item['category'] = 'documented'
    if self.mode == 'invented_ref' and data['positions']:
      data['positions'][0]['items'].append(
        {
          'text': 'Dato inventado.',
          'intervention_ids': ['inventado'],
          'category': 'unverified',
        }
      )
    return json.dumps(data, ensure_ascii=False)


def _previous(prompt: str) -> dict[str, Any]:
  start = prompt.find(_PREVIOUS)
  if start < 0:
    return {}
  line = prompt[start + len(_PREVIOUS) :].split('\n', 1)[0]
  try:
    data = json.loads(line)
  except ValueError:
    return {}
  return data if isinstance(data, dict) else {}


def _disagreement(batch: list[dict[str, str]]) -> list[dict[str, Any]]:
  first: dict[str, str] = {}
  for turn in batch:
    first.setdefault(turn['acr'], turn['id'])
  if len(first) < 2:
    return []
  (a, ida), (b, idb) = list(first.items())[:2]
  return [
    {
      'text': f'@{a} y @{b} discrepan sobre el enfoque.',
      'intervention_ids': [ida, idb],
      'category': 'opinion',
    }
  ]
