---
name: structured-reading-notes
description: "Turn a research paper (PDF or text) into section-aligned structured reading notes whose key statements point back to page/block evidence: a six-field paper card (research question, data, method and conditions, findings, conclusions, limitations), per-section notes in the paper's own order, searchable knowledge items and a verified evidence index. Use when a task asks to summarise a paper, build paper cards or reading notes, compare papers field by field, or answer with page-level evidence. Runs offline; every quote is re-checked against the source block."
license: MIT
---

# Structured reading notes (`pa06`)

One deterministic pass turns `paper -> notes`, with no model calls:

| Output (in `--out`) | Content |
|---|---|
| `result.json` | every field of the case's `output_contract` + `case_id` + `submission_meta` |
| `notes.md` | paper card, notes in the paper's own section order, knowledge table, coverage, gaps |
| `evidence.json` | every `locator -> verbatim quote` used, plus the anchor check |
| `coverage.json` / `validation.json` | coverage counters and the self-check result |

## When to use

Any task that gives you a paper (PDF, plain text or Markdown) and asks for notes,
a paper card, section summaries, knowledge items, or evidence-linked answers. Do not
use it for translation, knowledge-graph construction or citation formatting.

## One command

`SKILL=/skills/weekly-skill`; `PY=python3` (or `python` if `python3` is absent).

```bash
$PY $SKILL/scripts/notes.py run --case /input/case.json --out /app/output --work /app/work
```

- Reads `/input/case.json`, takes the material it names (`.pdf`/`.txt`/`.md`); if the
  case names nothing it scans `/input` for a PDF.
- Writes the four artefacts above and prints one JSON line: `status`, contract fill
  count, sections, knowledge items, anchors, gaps, violations, elapsed.
- Do this before reading the paper yourself: the deterministic pass already produces
  the notes, so your own tokens are only needed for what the paper does not state.

Optional inspection over the same files (never required to finish):

```bash
$PY $SKILL/scripts/notes.py query --out /app/output outline
$PY $SKILL/scripts/notes.py query --out /app/output search "learning rate"
$PY $SKILL/scripts/notes.py validate --case /input/case.json --result /app/output/result.json --parse /app/work/parse
```

`query` prints the coverage/first-line digest and searches the verified quotes.
`validate` re-reads the parsed blocks and exits 0 only when contract fields, locators
and verbatim quotes all hold.

## Evidence and locators

Every quoted line carries `p<page>:b<block>` (1-based page, 1-based block in reading
order). Verification normalises whitespace, ligatures and dash/quote variants and
requires an exact match, or a forward span of at most three blocks on the same page
(a sentence split by the layout). A quote that cannot be re-found is a violation, not
a warning.

## Completion and degradation

- **`complete`**: the required outputs exist and every `output_contract` field is
  filled. Information the paper does not state is written as `not_reported` for that
  field and listed in `submission_meta.degradations` with severity `info`. This is an
  information gap, **not** a failure, and it does not downgrade the run.
- **`partial`**: a contract field cannot be filled (it is `null`), or a required
  output is missing.
- **`failed`**: the material cannot be read (encrypted, no text layer, corrupt,
  renamed, zero-byte, no material). `result.json` is still written with the reason and
  no quotes.

Rules that never change: references are located and excluded from body notes; table
blocks, captions, footnotes and running headers are kept out of the prose; no OCR
text is invented; `complete` with a blocking degradation is rejected by the validator.

## Limits

- Fields are extractive: `text` is the paper's own sentence (or a short list of quoted
  settings), never rewritten by the script.
- Formula meaning, translation and cross-paper synthesis are out of scope.
- Scanned pages are reported, not guessed; PDFs are read with PyMuPDF, pdfplumber or
  pypdf when available, else with the bundled standard-library reader (`minipdf`), so
  plain text and PDFs both work with no third-party package installed.
- See `REFERENCE.md` for the field dictionary, result schema, contract shapes and
  verification steps; `README.md` for install and measured behaviour.
