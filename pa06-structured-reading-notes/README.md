# structured-reading-notes

Turns one research paper into notes that can be reviewed, compared and reused: a
six-field paper card, notes aligned to the paper's own sections, searchable knowledge
items, and an evidence index where every quote is re-found in the source block.

## Install and run

Copy this directory to `/skills/weekly-skill` (the harness does this for you), then:

```bash
PY=python3   # or python
$PY /skills/weekly-skill/scripts/notes.py run --case /input/case.json --out /app/output --work /app/work
$PY /skills/weekly-skill/scripts/notes.py validate --case /input/case.json --result /app/output/result.json --parse /app/work/parse
$PY /skills/weekly-skill/scripts/notes.py query --out /app/output outline
```

`run` is the whole task: it needs no model calls and no network. `validate` and
`query` are optional inspection commands.

## Outputs

`result.json` (contract-shaped, includes `case_id` and `submission_meta`), `notes.md`,
`evidence.json`, `coverage.json`, `validation.json`; the parsed blocks are kept at
`<work>/parse/parse_pack.json`.

## Dependencies

| Requirement | Status |
|---|---|
| Python 3.8+ | required |
| Standard library | enough for plain-text, Markdown and PDF (`minipdf` fallback) |
| PyMuPDF, pdfplumber or pypdf | optional, probed first; a faster/better path for PDFs |
| network, API keys, OCR | never used |

The chosen PDF backend is recorded in `submission_meta.sources`.

## Measured behaviour (this build)

| Material | Pages | Sections | Contract fields | Anchors | End-to-end |
|---|---|---|---|---|---|
| arXiv 1706.03762 (Transformer) | 15 | 22 (21 with body notes) | 7/7 filled | 64/64 verbatim | 0.3–0.7 s |
| arXiv 1810.04805 (BERT, two columns) | 16 | 17 | 7/7 filled | 56/56 verbatim | 0.3–0.6 s |
| 45-page stacked paper | 45 | 22 | — | 64/64 verbatim | ≈1 s |
| synthetic 2-page paper | 2 | 7 (incl. Limitations) | 6/6 filled | 12/12 verbatim | 0.1 s |
| Chinese plain-text paper | 1 (text) | 7 | — | 13/13 verbatim | 0.02 s |

Both real papers come out `complete` with `limitations` recorded as `not_reported`
(neither states one) and one information-gap entry. Unreadable materials (encrypted,
no text layer, zero-byte, truncated, renamed, missing) return `failed` with the reason
and zero quotes. See `REFERENCE.md` for field definitions, schema and verification.

## Minimal example (example only)

`examples/case.example.json` + `examples/example_paper.txt` are synthetic. Running the
command above on that case produces a result whose first fields look like this
(**see `examples/` for the input; output excerpt, not a formal case result**):

```json
{
  "case_id": "example-text-paper",
  "paper_card": {
    "title": "Synthetic Study of Widget Throughput under Load",
    "research_question": {"status": "reported",
      "text": "We study whether widget throughput degrades under sustained load.",
      "evidence": [{"locator": "p1:b3", "quote": "We study whether widget throughput degrades under sustained load."}]},
    "limitations": {"status": "reported", "text": "We leave cross-datacenter replication to future work."}
  },
  "status": "complete"
}
```

## Reuse and limits

`noteskit/` is importable (`reader.load_material`, `noter.refine/build_card`, ...).
The notes are extractive: fields quote the paper instead of rewriting it. Formula
meaning, translation and cross-paper synthesis are out of scope; scanned pages degrade
to `failed`/`no_text_layer` instead of guessed text.

Licence: MIT. See `NOTICE.md` for provenance.
