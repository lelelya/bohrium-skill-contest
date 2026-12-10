---
name: research-pdf-parser
description: "Parse a scientific PDF into a locatable structured result: reading-order text, section hierarchy, tables with rows/cells, figure captions, numbered equations, references, running headers/footers and footnotes, every block addressed as p<page>:b<block>. Use this skill whenever a task gives you a PDF (paper, preprint, report) and asks to read it, extract text/tables/sections/figures/equations/references, answer questions with page evidence, or produce a structured result.json from it. Runs offline; no API keys."
license: MIT
---

# Research PDF parser (pdflit)

## What this skill gives you

One deterministic pass turns `input PDF -> parse pack -> result.json`:

| Artifact | Content |
|---|---|
| `parse/parse_pack.json` | blocks, sections+outline, tables, figures, equations, references, footnotes, headers/footers, degradations |
| `parse/fulltext.md` | reading-order text, one line per locatable block (`[p3:b12] ...`) |
| `parse/outline.md` | section tree + table/figure/equation index (cheap to read) |
| `parse/tables.md` | recovered tables as Markdown, with `reliable=` flag |
| `parse/evidence.json` | locator → verbatim source text (used for self-checks) |
| `result.json` | every field of the case's `output_contract` + `case_id`, with `submission_meta` |

Rules baked into the code: text is copied from the PDF text layer; a page with
no text layer is reported, never guessed; a table that cannot be validated is
flagged `reliable: false`; every paragraph/table/figure/equation carries a
`p<page>:b<block>` locator that the validator re-checks against the source.

## When to use

Use it when the task involves **reading a PDF** or producing a structured
document result. If the case has no PDF, this skill does not apply.

## Workflow (about 6 tool calls)

Set `SKILL=/skills/weekly-skill` (the harness installs it there). Detect Python
once:

```bash
command -v python3 >/dev/null 2>&1 && PY=python3 || PY=python
```

### 1. Parse the PDF(s) referenced by the case

```bash
$PY $SKILL/scripts/parse_pdf.py --case /input/case.json --out /app/work/parse
```

- The script reads `/input/case.json`, finds every `.pdf` path inside it (and
  falls back to `/input/*.pdf`). If discovery fails, pass the file explicitly:
  `--pdf /input/<name>.pdf`.
- It writes `parse/run.log` (backend versions, timings, degradations) and a
  one-line JSON summary. `"status": "partial"|"failed"` is an honest outcome,
  not a script error.
- Backends are probed automatically: PyMuPDF -> pdfplumber -> pypdf -> bundled
  pure-Python `minipdf`. The chosen backend is recorded in the pack.

### 2. Build `result.json` from the contract

```bash
$PY $SKILL/scripts/make_result.py --case /input/case.json \
    --parse /app/work/parse --out /app/output/result.json
```

This fills every `output_contract` field by semantic matching and writes
`/app/output/contract_report.json` + `validation.json`. **Do this before reading
anything yourself**: the bulk of the answer is generated deterministically, so
your own output tokens are only used for case-specific work.

If the case asks questions or has fields the parser cannot derive (the report's
`unfilled` list), continue to step 3. Otherwise go to step 4.

### 3. Answer / patch only what the script cannot

Read `parse/outline.md` and search instead of dumping the paper:

```bash
$PY $SKILL/scripts/query.py --parse /app/work/parse outline
$PY $SKILL/scripts/query.py --parse /app/work/parse search "learning rate schedule" --limit 6
$PY $SKILL/scripts/query.py --parse /app/work/parse section p5:b2
```

Write only the incremental values, with a locator for evidence:

```json
{"answers": [{"question": "...", "answer": "...", "locator": "p5:b2"}]}
```

Save it as `/app/work/patch.json` and re-run step 2 with `--patch
/app/work/patch.json`. Field paths are the contract's own names
(`document.title`, `sections`, ...); you can also add new top-level keys.

**Never retype extracted body text.** Quote at most the sentence you need; a
paragraph you retype is a paragraph that will fail verbatim verification.

### 4. Self-check (must pass before you stop)

```bash
$PY $SKILL/scripts/validate_result.py --case /input/case.json \
    --result /app/output/result.json --parse /app/work/parse
```

- Exit 0 and `violations=0` is the bar. It checks: contract coverage, declared
  types, `case_id`, locator syntax/existence, verbatim anchoring of every text
  that carries a locator, and honesty (`complete` cannot coexist with
  degradations or null required fields).
- Warnings are acceptable; violations must be fixed (fill the field via
  `--patch`, use the script's text, or downgrade `status` with
  `--status partial`).
- Keep `result.json` honest: a `partial` result with clear limits is better
  than a `complete` claim that the validator rejects.

### 5. Stop with deliverables in place

`/app/output/result.json` must exist and contain every contract field plus
`case_id`. The copies in `/app/output/parse/` (fulltext/outline/tables/evidence)
are the review trail; leave them there.

## Failure handling (never invent)

| Situation | What the script does | What you do |
|---|---|---|
| encrypted PDF | `status=failed`, `kind=encrypted` | report it; do not guess content |
| no text layer / scanned page | page listed in `degradations.no_text_layer` | report the page; no OCR text is invented |
| zero-byte/truncated/renamed file | `status=failed`, `kind=pdf_unreadable` | report the reason from `run.log` |
| no PDF in the case | `status=failed`, `kind=no_pdf_found` | state that the material is missing |
| unreadable table | `reliable=false` + uncertainty | keep the flag, do not present it as exact |
| missing symbols/glyphs | `degradations.equation_symbols_uncertain` | mark the equation uncertain |
| Python unavailable | - | fall back to the harness PDF tool, fill the same `result.json` fields manually, and set status `partial` with a degradation |

## Scope and limits

- Focus: text, reading order, sections, tables, captions, equations, references,
  locators, honest degradation. Formula meaning, translation and summarisation
  are out of scope.
- Scanned PDFs have no OCR engine here; they degrade honestly.
- Tables are `reliable` only with a geometric/structural check; merged cells and
  spanning headers are kept as wide cells (flagged), not split by guesswork.
- The parser never calls the network and needs no key. See `README.md` and
  `references/schema.md` for the full field reference.
