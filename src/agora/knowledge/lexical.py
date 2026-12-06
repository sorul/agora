"""Local lexical scoring used to rerank dense retrieval candidates.

BM25 over the candidate pool only: no inverted index, no new dependency,
and it works on any existing index. Texts are folded (MacRoman mojibake
repaired, accents and case removed), split into words, stripped of
Spanish function words and of the conversational filler of moderator
questions, and truncated to a short prefix as a crude, language-agnostic
stemmer (`viviendas` and `vivienda` share `vivien`). Nothing here is
topic specific.
"""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence

from agora.knowledge.extraction.mojibake import repair_mojibake

STEM_CHARS = 6
_WORD = re.compile(r'[a-z0-9]+')

# Spanish function words plus the filler of debate questions.
_STOP_WORDS_TEXT = """
  a al algo algun alguna algunas alguno algunos ante antes aqui asi aun
  bajo bien cada como con contra cual cuales cuando cuanto de del desde
  donde dos el ella ellas ello ellos en entre era eran es esa esas ese eso
  esos esta estan estar estas este esto estos fue fueron ha han hasta hay
  la las le les lo los mas me mi mientras mis mucho muy nada ni no nos
  nosotros nuestra nuestras nuestro nuestros o os otra otras otro otros
  para pero poco por porque que quien quienes se sea sean segun ser si
  sido sin sino sobre son su sus tambien tan tanto te tiene tienen todo
  todos tras tu tus un una unas uno unos usted ustedes vosotros vuestra
  vuestras vuestro vuestros y ya yo
  opinion opinais opina pensais piensa piensan quiero queremos saber
  decis dice proponeis propone posicion postura respecto acerca hablar
  hablemos explicad explique cree creeis debe deberia hacer haria hariais
  the of and to in on for with about what how is are
"""
STOP_WORDS = frozenset(_STOP_WORDS_TEXT.split())


def fold(text: str) -> str:
  """Mojibake repaired, accents removed and case folded."""
  decomposed = unicodedata.normalize('NFKD', repair_mojibake(text))
  bare = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
  return bare.casefold()


def terms(text: str) -> list[str]:
  """Stemmed content words of `text`, in order."""
  return [
    word[:STEM_CHARS]
    for word in _WORD.findall(fold(text))
    if word not in STOP_WORDS and (len(word) > 2 or word.isdigit())
  ]


def bm25_scores(
  query: str,
  texts: Sequence[str],
  *,
  k1: float = 1.2,
  b: float = 0.75,
) -> list[float]:
  """BM25 of `query` against each text, with document frequencies taken
  from `texts` themselves; all zeros when the query has no content
  word."""
  query_terms = set(terms(query))
  if not query_terms or not texts:
    return [0.0] * len(texts)
  bags = [Counter(terms(text)) for text in texts]
  lengths = [sum(bag.values()) for bag in bags]
  average = sum(lengths) / len(lengths) or 1.0
  count = len(texts)
  scores: list[float] = []
  for bag, length in zip(bags, lengths, strict=True):
    score = 0.0
    for term in query_terms:
      frequency = bag.get(term, 0)
      if not frequency:
        continue
      found = sum(1 for other in bags if term in other)
      idf = math.log(1 + (count - found + 0.5) / (found + 0.5))
      norm = frequency + k1 * (1 - b + b * length / average)
      score += idf * frequency * (k1 + 1) / norm
    scores.append(score)
  return scores


def normalized_bm25(query: str, texts: Sequence[str]) -> list[float]:
  """`bm25_scores` scaled to [0, 1] by the best score of the pool."""
  scores = bm25_scores(query, texts)
  best = max(scores, default=0.0)
  if best <= 0:
    return [0.0] * len(texts)
  return [score / best for score in scores]
