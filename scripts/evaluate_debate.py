"""Print a deterministic quality report of a stored debate.

Usage: poetry run python scripts/evaluate_debate.py <debate-id>
       [--database data/agora.db]

The database is opened read-only; nothing is written.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agora.evaluation.report import load_debate, render


def main(argv: list[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('debate_id')
  parser.add_argument('--database', type=Path, default=Path('data/agora.db'))
  args = parser.parse_args(argv)
  try:
    question, score = load_debate(args.database, args.debate_id)
  except LookupError as error:
    print(error, file=sys.stderr)
    return 1
  sys.stdout.write(render(args.debate_id, question, score))
  return 0


if __name__ == '__main__':
  raise SystemExit(main())
