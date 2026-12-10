---
name: structured-reading-notes
description: "Turn a research paper (PDF or text) into section-aligned structured reading notes whose key statements point back to page/block evidence: a six-field paper card (research question, data, method and conditions, findings, conclusions, limitations), per-section notes in the paper's own order, searchable knowledge items and a verified evidence index. Use when a task asks to summarise a paper, build paper cards or reading notes, compare papers field by field, or answer with page-level evidence. Runs offline; every quote is re-checked against the source block."
license: MIT
---

# Structured reading notes (`pa06`)

One deterministic pass turns `paper -> notes`, with no model calls. It writes
`result.json` (every `output_contract` field + `case_id` + `submission_meta`),
`notes.md` (paper card, section notes, knowledge table, coverage, gaps),
`evidence.json` (locator -> verbatim quote), `coverage.json` and `validation.json`.

## When to use

Any task that gives you a paper (PDF, plain text or Markdown) and asks for notes,
a paper card, section summaries, knowledge items, or evidence-linked answers. Not for
translation, knowledge-graph construction or citation formatting.

## One command

`SKILL=/skills/weekly-skill`; `PY=python3` (or `python`).

```bash
$PY $SKILL/scripts/notes.py run --case /input/case.json --out /app/output --work /app/work
```

- Reads `/input/case.json`, takes the material it names (`.pdf`/`.txt`/`.md`); scans
  `/input` for a PDF when the case names none. Prints one JSON line: status, contract
  fill count, sections, knowledge items, anchors, gaps, violations, elapsed.
- Run it before reading the paper yourself: the deterministic pass already writes the
  notes, so your own tokens are only needed for what the paper does not state.

Optional inspection over the same files (never required to finish):

```bash
$PY $SKILL/scripts/notes.py query --out /app/output outline
$PY $SKILL/scripts/notes.py query --out /app/output search "learning rate"
$PY $SKILL/scripts/notes.py validate --case /input/case.json --result /app/output/result.json --parse /app/work/parse
```

`query` prints the coverage digest and searches the verified quotes. `validate`
re-reads the parsed blocks and states its `verification_scope`: a pass means every
quote matches its own source block, **not** that the layout or the semantics are right.

## Re-run and override (when the first result looks wrong)

`run` takes explicit overrides; use them instead of editing output by hand:

```bash
$PY $SKILL/scripts/notes.py run --case /input/case.json --out /app/output --work /app/work \
    --material /input/other.pdf --backend pymupdf --max-pages 40 --case-id my-case --status partial
```

`--material` (repeatable) overrides discovery; `--backend
auto|pymupdf|pdfplumber|pypdf|minipdf` pins the reader (`minipdf` is the offline
standard-library fallback); `--max-pages` truncates long files; `--case-id` supplies a
missing id; `--status partial` downgrades deliberately. Re-run when `degradations`
lists rejected headings / excluded tables / excluded boilerplate, or when `validate`
reports a violation. Runs are deterministic: change an input or flag, then re-run once.

## Evidence and locators

Every quoted line carries `p<page>:b<block>` (1-based page, block in reading order).
Verification normalises whitespace, ligatures and dash/quote variants and requires an
exact match, or a forward span of at most three blocks on the same page (a sentence
split by the layout). A quote that cannot be re-found is a violation, not a warning.

## Completion and degradation

- **`complete`**: required outputs exist and every `output_contract` field is filled.
  Information the paper does not state is written as `not_reported` for that field and
  listed in `submission_meta.degradations` (severity `info`). That is an information
  gap, **not** a failure, and it does not downgrade the run.
- **`partial`**: a contract field cannot be filled (it is `null`) or an output is missing.
- **`failed`**: the material cannot be read (encrypted, no text layer, corrupt, renamed,
  zero-byte, no material). `result.json` is still written with the reason and no quotes.

Never changed: references are excluded from body notes; table rows, captions,
footnotes, running headers and licence lines stay out of the prose; no OCR text is
invented; `complete` with a blocking degradation is rejected by the validator.

## Limits

- Fields are extractive: `text` is the paper's own sentence (or a quoted setting).
- Formula meaning, translation and cross-paper synthesis are out of scope.
- Scanned pages are reported, not guessed. A PDF needs PyMuPDF, pdfplumber or pypdf, or
  the bundled standard-library `minipdf` fallback (last in the chain).
- See `REFERENCE.md` for fields, schema, contract shapes and verification; `README.md`
  for install and measured behaviour.
