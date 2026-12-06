# Phase 6.1 — PDF extraction repair and hybrid retrieval

This document covers the documentary side of Phase 6.1: corrupted text in
the Democracia 21 programme (S4) and retrieval quality (S3).

## Root causes

### Corrupted characters (`GESTIîN`, `PòBLICA`, `Clnico`, `quirfanos`)

The cause is the PDF fonts. Persistence, normalization and export are
not involved.

- The Democracia 21 PDF embeds InterTight TrueType subsets that have no
  `/ToUnicode` map and no `/Encoding`. The producer wrote MacRoman codes.
- pypdf 7.1.0 has no mapping for those codes and reads each byte as the
  Latin-1 code point with the same number.
  - Lowercase accents land on C1 control characters, for example
    `0x97` becomes U+0097 instead of `ó`. These are invisible, so
    `Clínico` reads as `Clnico`.
  - Uppercase accents and punctuation land on real-looking Latin-1
    characters: `î`→`Ó`, `ò`→`Ú`, `ç`→`Á`, `Ñ`→`—`, `É`→`…`, and
    `Ò…Ó`→`“…”`.
- The same pages also contain correct text from fonts that do have
  `/ToUnicode`, such as `ENERGÉTICA` and `año`. A blanket character
  remap would therefore corrupt valid text.
- The corrupted text was stored as-is in the Qdrant payload. That
  affected embeddings, lexical matching and citation excerpts.
- 1,216 C1 characters and 38 case anomalies were measured in the
  original extraction. PP and PSOE have none.

### Retrieval

- Retrieval was dense only (multilingual-e5-small, cosine floor 0.82),
  with no lexical signal and no table-of-contents handling.
- Every Democracia 21 chunk carried the running header
  `www.democracia21.es` and a section title.
- The tables of contents (PP page 7, PSOE pages 2–4) list every topic,
  so they match many queries but support none. One of them was
  retrieved during the healthcare debate.
- Query construction (`orchestration/grounding.py`: topic plus the
  opponent's turn, not the moderator's question) is owned by the
  orchestration work, not by this change.

## Changes

### Extraction (`src/agora/knowledge/extraction/`)

- **Per-font repair** (`pdf.py`): a first pass uses pypdf's
  `visitor_text` to collect the text each font emits.
  - A font qualifies if it has neither `/ToUnicode` nor `/Encoding` and
    its own text contains characters that genuine text never has (C1
    controls, or a lowercase accent inside an uppercase word).
  - A qualifying font is marked `/MacRomanEncoding`, but only when
    reading it that way lowers its anomaly count. The page is then
    extracted again.
  - Only the in-memory reader changes. The uploaded file is not touched.
- **Text-level safety net** (`mojibake.py`): it runs only when the
  document carries the C1 signature.
  - C1 controls are always remapped, because they are never legitimate
    text.
  - The ambiguous Latin-1 look-alikes are remapped only in contexts that
    valid text does not produce: inside uppercase words, a stray `Ñ`
    next to lowercase text, or paired `Ò…Ó` quotes.
- **Layout** (`layout.py`):
  - Running headers and footers are removed. A short line counts as
    running when it appears in the top or bottom three lines of at least
    half the pages, or of three consecutive pages.
  - Digits are ignored when comparing short lines, so page numbers are
    removed too. The page numbers of the segments are preserved.
  - A word hyphenated across a line break (`anti-`/`cipada`,
    `Par -`/`tido`) is joined, and so is a line that continues with a
    lowercase word. Paragraph breaks, list items and lines that start
    with an uppercase letter are kept.
- **Quality report** (`knowledge/quality.py`, `ExtractionQuality`): it
  counts C1, replacement, control and case-anomaly characters before
  and after repair, plus repaired fonts, removed running lines and
  joined line breaks. A suspicious result is logged as a warning, and a
  repaired one at info level.
- `extract_pdf_raw_pages` keeps the pre-6.1 extraction for diagnostics
  and the benchmark.

### Retrieval (`src/agora/knowledge/retrieval.py`, `toc.py`, `lexical.py`)

All of this works at query time, so it applies to the existing index
without reindexing.

- **Candidate pool**: each search fetches
  `retrieval_candidate_multiplier` × the passages it needs. The default
  multiplier is 4.
- **Table-of-contents filter** (`retrieval_filter_toc`): the detector
  looks at layout only. A chunk is a table of contents when it has at
  least 3 page references (`- Pág. 12`, dot leaders, a title ending in a
  page number) and at least one per 25 words, and fewer sentences than
  references plus numbered headings.
  - On the 722 improved chunks of the corpus it flags exactly the 17
    chunks on the TOC pages, with no false positives.
- **Hybrid ranking**: candidates are ordered by dense score plus
  `retrieval_lexical_weight` × BM25. BM25 is normalized over the
  candidate pool.
  - The text is folded first: mojibake repaired, accents and case
    removed, Spanish function words and generic question filler
    dropped, and a 6-character prefix used as the stem.
  - The lists are generic and contain no topic synonyms. No new
    dependency is added.
- **`min_score` semantics are unchanged**: admission still uses the
  dense cosine score, so lexical overlap never admits an irrelevant
  passage. The returned `score` is the dense score.
- **The party quota is unchanged**: the own-party slots are ranked
  within the own-party pool.
- The constructor defaults (`1`, `0.0`, `False`) reproduce the old
  dense ranking exactly. Only `build_retrieval_service` reads the new
  settings.
- Query expansion with synonym lists was not implemented. It would need
  topic-specific vocabularies, which the brief forbids.

New settings in `src/agora/config.py`:

```
AGORA_RETRIEVAL_CANDIDATE_MULTIPLIER=4
AGORA_RETRIEVAL_LEXICAL_WEIGHT=0.02
AGORA_RETRIEVAL_FILTER_TOC=true
```

## Benchmark

```
poetry run python scripts/retrieval_benchmark.py [--work-dir DIR] [--sweep 0.0,0.05]
```

- **Isolation**:
  - The stored originals in `data/documents` are only read.
  - The e5 model is loaded from `data/models` with `local_files_only`.
  - Two Qdrant indexes are built in a new temporary directory.
  - `data/qdrant` and `data/agora.db` are never opened. A file listing
    of `data/` was identical before and after the run.
- **Query set** (`benchmarks/retrieval/queries.json`): 7 topics
  (Healthcare, Housing, Taxation, Electoral reform, Judicial
  independence, Immigration, Energy) × 3 parties = 21 queries. Each one
  goes through `search_for_party`, the same way a debate turn does.
- **Relevance** is deterministic:
  - A retrieved chunk is relevant when its folded text matches one of
    the topic's regular expressions.
  - Pages annotated as tables of contents never count as relevant.
  - Each topic also lists 4–6 reference passages, given as a document
    plus a distinctive phrase found by reading the documents.
- **Metrics**, at K = 6:
  - P@K: relevant passages / K.
  - R@K: reference passages found / annotated reference passages.
  - Coverage: queries with at least one relevant passage.
  - Irrelevant rate: irrelevant passages / passages returned.
  - Latency: mean and p95 of query embedding plus search, warm, on CPU.

Measured on 2026-11-28 (667 baseline chunks, 722 improved chunks):

| config | P@6 | R@6 | coverage | irrelevant rate | passages/query | TOC passages | latency mean ms | latency p95 ms |
|---|---|---|---|---|---|---|---|---|
| baseline | 0.667 | 0.339 | 1.000 | 0.097 | 4.43 | 0 | 28.4 | 31.0 |
| repair-only | 0.690 | 0.327 | 1.000 | 0.074 | 4.48 | 0 | 30.1 | 32.5 |
| rerank-only | 0.659 | 0.339 | 1.000 | 0.135 | 4.57 | 0 | 38.3 | 41.1 |
| **improved** (w=0.02) | **0.738** | **0.383** | 1.000 | 0.114 | 5.00 | 0 | 37.5 | 40.8 |
| improved w=0.0 | 0.754 | 0.335 | 1.000 | 0.087 | 4.95 | 0 | 35.1 | 37.6 |
| improved w=0.05 | 0.706 | 0.363 | 1.000 | 0.152 | 5.00 | 0 | 35.5 | 39.7 |

How to read the results:

- **The repaired extraction is the largest gain.** `repair-only`
  already beats the baseline on P@6 and on the irrelevant rate.
- **The larger pool fills more slots.** `improved` returns 5.0 passages
  per query against 4.4 in the baseline, while the irrelevant rate
  stays near 10%.
- **The lexical weight trades precision for recall.** Weight 0 gives
  the best P@6, and weight 0.02 the best R@6 with near-best P@6, so
  0.02 is the default. Higher weights lose on every metric.
- **Lexical reranking alone does not help** on the corrupted baseline
  text (`rerank-only`).
- **No TOC passage reached the top 6 in any configuration**, because
  these questions score the tables of contents below 0.82. The filter
  matters for long composite queries, such as the debate's reply query
  that retrieved PP page 7. It is covered by the unit tests.
- Latency rises by about 9 ms per query (pool of 24 plus BM25), which
  is negligible next to LLM calls.

## Reprocessing stored documents

Already indexed documents keep their old chunks until they are
reprocessed. The retrieval changes, however, apply immediately.

```
# dry run: per-document quality report, nothing written
poetry run python scripts/reprocess_documents.py
poetry run python scripts/reprocess_documents.py --document doc-5c82b54685aa5676

# apply (stop the API server first: Qdrant local mode allows one process)
poetry run python scripts/reprocess_documents.py --apply --document doc-5c82b54685aa5676
poetry run python scripts/reprocess_documents.py --apply --all-suspicious
```

- **Dry run**: reads the managed copies and opens SQLite read-only. It
  prints the quality before and after repair, the chunk count stored
  and after reprocess, and an example of a repaired line.
- **Apply**: calls `IngestionService.reindex(force=True)`, the same path
  as `POST /documents/{id}/reindex?force=true`.
- **Safety**:
  - The uploaded originals are never modified or deleted.
  - Document ids and metadata are kept.
  - Nothing runs automatically.
- **Historical citations** keep the excerpt snapshot stored with each
  intervention and claim. Chunk ids are positional
  (`<document>:<index>`), so after a reprocess an old chunk id may
  resolve to a different passage. The stored excerpt remains the
  reference for past debates.

Dry-run output for the current corpus:

```
doc-5c82b54685aa5676  democracia_21.pdf  party=democracia21  status=indexed
  suspicious chars 1254 -> 0 (C1 1216 -> 0, ...); repaired fonts 26; running lines removed 74; line breaks joined 615; suspicious no
  chunks 107 stored -> 111 after reprocess; would change: yes
  e.g. stored : 'UNA EDUCACIîN PARA EL SIGLO 21'
       reproc.: 'UNA EDUCACIÓN PARA EL SIGLO 21'
doc-5a801e1a54b7d57e  pp.pdf    chunks 223 -> 236 (65 page numbers removed, 1237 joins)
doc-4f4e0778efeb8808  psoe.pdf  chunks 337 -> 375 (151 page numbers removed, 2192 joins)
```

## Limitations

- **Extraction repair**:
  - The repair covers fonts that lack a Unicode mapping and were written
    in MacRoman. Other legacy encodings without a signature cannot be
    detected; they are only flagged when they produce
    control/replacement characters.
  - A hyphen at a line end followed by a lowercase word is always
    treated as a word split. A real compound broken there (`ex-`/`novio`)
    loses its hyphen.
  - A section's running title is removed together with the header,
    including on the section's first page.
- **Benchmark**:
  - Relevance is pattern-based and topic-level. It is reproducible, but
    it does not replace human relevance judgments.
  - BM25 statistics come from the candidate pool, not the whole corpus.
  - The corpus has three programmes and 21 queries, so differences of
    about 0.02 are within noise.
- **Not changed here**: the reply query built by the orchestration
  (moderator question versus opponent turn), and flagging tables of
  contents at ingestion, which would need a payload/model change.
