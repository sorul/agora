# Phase 6.1 — Spokesperson quality (speaker side)

Scope: specs S1 (naturalness), S2 (argumentative freedom), S7
(progression) and S11 (speaker prompt size). Verifier, retrieval
ranking, PDF repair and citation UI are covered elsewhere.

## Root causes

- **Prompt mandated report-style speech.** The system prompt ordered the
  literal «No consta documentación de {partido} sobre este punto», the
  temporal rules ordered "indica qué versión o fecha citas en cada caso",
  every undocumented argument had to be marked `[hipotético]` and "kept
  apart" from documented positions, and the opening asked to "expón lo
  que consta en los documentos… y, si no consta nada, dilo". Nothing
  forbade headings or numbered lists; one persona style even asks for
  "ideas numeradas".
- **Retrieval query ignored the moderator.** It was the topic plus the
  raw last turn (with `[F#]`, `[hipotético]`, `@` noise) cut at 1000
  characters mid-word; the directed question was never included.
- **Web query repeated opinion framing.** The moderator text went to the
  search verbatim ("Quiero saber vuestra opinion sobre…").
- **Gap detector fired on rebuttals.** `declares_missing_evidence`
  matched "el PP no aborda…", triggering a web retry for a turn that was
  criticising another party.
- **No progression signal.** Repetition was only checked against the
  speaker's own turns; pending challenges reached the prompt without
  their content; no instruction asked for new reasoning.

## Changes

- `orchestration/prompts.py`
  - New «Cómo intervenir» block: first person, answer the question
    first, engage the other participants' concrete arguments, explain
    rationale and trade-offs instead of listing measures, continuous
    prose (no headings, lists, bold, intros or closings; the persona
    style sets tone, not format), no talk about fragments, retrieval,
    versions or publication dates.
  - Epistemic categories stay explicit: documented positions carry
    `[F#]`; interpretations and hypotheses are phrased as such
    ("a mi juicio", "si…") and tagged once per passage with
    `[hipotético]`; never an official commitment; never inferred from
    ideology.
  - Missing own documents: say so naturally and give a qualified,
    undocumented perspective on trade-offs instead of refusing. The
    mandated literal phrase is gone.
  - Temporal rules keep integrity (old programme ≠ current position,
    never invent dates) but only mention dates when they matter.
  - Opening: "responde directamente a la pregunta…". Replies add a
    progression rule (do not restate already argued proposals unless to
    clarify, rebut or add evidence).
  - Pending challenges carry a short excerpt of what was asked
    (`challenge_excerpt`, ≤200 chars, the sentence mentioning the
    speaker). Without a memory summary, turns of the topic older than
    the recent window are listed one line each (`discussed_line`).
  - Removed the user-prompt reminder that repeated the system citation
    rules when evidence is present (duplicated context).
- `orchestration/grounding.py`
  - `build_retrieval_query(question, recent, *, moderator=None)`: adds
    the moderator's message the turn answers, strips bracketed markers
    and `@` mentions from the last turn, cuts on a word boundary.
  - `build_web_query`: deterministic neutral reformulation — drops
    mentions, opinion framing ("vuestra opinión sobre", "qué pensáis
    de", "estáis a favor o en contra de"…) and loaded wording ("serio",
    "que avale" → "sobre"), then appends
    `: datos oficiales, estudios y evaluaciones`; still bounded to
    `MAX_WEB_QUERY_CHARS`, no extra LLM call.
  - `declares_missing_evidence`: a match counts only when its clause is
    first-person/own-party, or is not about another party (article +
    acronym, «de <Nombre>», «su/vuestro programa», third-person
    pronouns, or an `@` mention after the phrase).
- `orchestration/repetition.py`: `RepetitionCheck.restated` reports a
  turn restating another party's turn of the segment (same n-gram /
  embedding signals and meaningful-change exemption; exempt when it
  cites a passage that turn did not). It is not a stored flag (the flag
  kind enum, DB check and UI labels are "same party"), never
  deprioritizes and never regenerates: it is logged
  (`repetition.restated`) and the speaker's next prompt gets a short
  redirect (`restatement_note`).
- `orchestration/graph.py`: wires the moderator text into the retrieval
  query, challenge excerpts, the discussed lines and restatements.
- `llm/fake_responder.py`: natural first-person gap sentences
  (`NO_OWN_DOCUMENTS`, `NO_EVIDENCE`) that still trigger the web retry.

## Before / after key instructions

| Before | After |
|---|---|
| «Si ningún fragmento de @X trata el tema, dilo explícitamente: «No consta documentación de {name} sobre este punto».» | «Si los documentos de @X no tratan la cuestión, no te niegues a debatir: dilo con naturalidad (por ejemplo, que vuestro programa no lo detalla) y razona ventajas, inconvenientes y contrapartidas como perspectiva no documentada, sin inventar compromisos.» |
| «Todo argumento sin respaldo documental es hipotético: márcalo con [hipotético] y sepáralo de las posiciones documentadas.» | «Distingue posiciones documentadas (con su marcador), interpretación razonada, propuestas hipotéticas, datos empíricos y predicciones u opiniones. Di la interpretación y las hipótesis como tales («a mi juicio», «si…») y márcalas una sola vez con [hipotético] al final del pasaje. Nunca presentes una interpretación como un compromiso oficial del partido.» |
| «Si recuperas varias versiones de una misma fuente, indica qué versión o fecha citas en cada caso…» | «No hables de fragmentos, documentos recuperados, búsquedas, versiones ni fechas de publicación: las citas ya lo muestran.» + «si la fecha importa, dilo con naturalidad» |
| Opening: «expón lo que consta en los documentos de {name} sobre la pregunta inicial y, si no consta nada, dilo.» | «responde directamente a la pregunta y explica los argumentos que sostienen tu posición.» |
| Pending challenge: «- @PP (pregunta, intervención n.º 3)» | «- @PP (pregunta, intervención n.º 3): «¿Cómo financiaría…?»» |
| Web query: «Quiero saber vuestra opinion sobre la privatizacion de la salud.» | «la privatizacion de la salud: datos oficiales, estudios y evaluaciones» |

## Measured prompt sizes

Characters (tokens ≈ chars / 4), measured with the prompt builders on
the same fixture (PSOE speaker, seed personas, no evidence) and with
`tests/orchestration/test_prompt_sizes.py` (3-round FakeLLM documentary
debate, 9 intervention calls).

| Measure | Before | After |
|---|---|---|
| System prompt | 3,616 (~904 tok) | 4,569 (~1,142 tok) |
| User prompt, opening | 624 | 713 |
| User prompt, reply | 616 | 958 |
| Fixture debate, intervention calls total | 54,960 (~13,740 tok) | 75,127 (~18,781 tok) |
| Fixture debate, largest intervention prompt | 7,607 | 10,601 |

The fixture-debate rows ran in a shared working tree where parallel
retrieval changes also landed: with this change reverted and those kept,
the same fixture measured 66,656 chars (max 9,576). The speaker-prompt
delta of this change is therefore +8,471 chars (~+2,118 tokens over 9
calls, ~+235 tokens per call), matching the system prompt growth.

After integrating every Phase 6.1 unit (fake claims restated as party
positions, the fake's addressee chosen independently of the prompt),
the same test measures 63,443 intervention chars (max 8,632; +15.4 %
over 54,960), claim extraction 12,058 (from 8,939), fact-check 11,268
(from 10,098); these are the new `BASELINE` of `test_prompt_sizes.py`.

The system prompt grows ~240 tokens per call: the new conversational
and epistemic rules are required by S1/S2 and were compressed (merged
rules, shorter examples, a dropped duplicate of the citation rules in
the user prompt). Reply prompts add the progression rule (~300 chars).
