# REFERENCE — fields, schema, method, verification

## 1. Field dictionary

Every note is a field with a value, a status and evidence. Evidence is a list of
`{locator, quote, page}` where `quote` is verbatim text from the block named by
`locator`.

| Status | Meaning |
|---|---|
| `reported` | the field's text is the paper's own sentence (or quoted settings) |
| `inferred` | a quote from a section whose role only partly answers the field (e.g. no conclusion section, so the last body paragraph is quoted) |
| `not_reported` | nothing in the searched scope matched; `searched` records scope and cue terms |

### `research_question`
What the paper studies. Cues: "we propose/study/introduce", "this paper", "we ask",
"whether", "?"; fallback: opening sentence of Abstract/Introduction (`inferred`).

### `data`
Corpora and sizes. Cues: dataset/corpus/benchmark, "we use/train on", "consists of",
splits. `datasets[]` holds `{name, size, locator, quote}`; `size` is only filled when
the paper states a number **with a unit** ("4.5 million sentence pairs").

### `method`
How it is done, plus conditions. `text` is the best method sentence;
`conditions[]` holds `{name, value, locator, quote}` for named settings (batch size,
learning rate, dropout, layers, heads, epochs, trees, depth, beam, GPU count, run
time, and symbolic settings such as `N = 6`, `d_model = 512`, `β1 = 0.9`). Three
extractors feed it: name→value, value→name ("300 trees") and symbol assignment;
duplicates merge by (name, numeric value).

### `findings`
What the paper found. `results[]` holds `{metric, value, direction, dataset, locator,
quote}`: the number nearest the metric, excluding years and citation numbers, table
rows filtered earlier. If the same metric+dataset appears with different values, the
selected sentence is kept as-is; no averaging is performed anywhere.

### `conclusions`
What the authors conclude. Cues from Conclusion/Discussion; fallback order:
conclusion-section opening sentence, then the last body paragraph before the
references (`inferred`).

### `limitations`
Stated or clearly implied limits. Cues: limitation, future work, "we leave", "did not
evaluate", "only", "cannot", "remains". If the paper states none, the field is
`not_reported` with the searched sections and cue terms — it is never filled with a
generic statement. (Neither paper in the measured set has a limitations section.)

`basis` on a field explains the choice: `cue`, `section_opening_sentence`,
`section_number_richest_sentence`, `last_body_paragraph`, `agent`.

## 2. Locators and verification

```
p<page>:b<block>        page 3, block 7 (1-based; reading order within the page)
```

Both sides are normalised before matching: whitespace collapsed, ligatures expanded
(`fi/fl/ff`), NFKC, minus/hyphen and curly-quote variants folded, lowercased. The
match must be an exact substring of the named block, or of the named block plus at
most two following blocks on the same page (a sentence split by the layout); the
`match` field records `block` or `span`. Nothing is "close enough": no fuzzy match, no
invented page numbers.

## 3. result.json

Top level always contains `case_id`, `status`, the contract fields (exactly as the
contract names them) and `submission_meta`. When the case declares no contract, the
default schema is emitted: `paper_card`, `sections`, `knowledge_items`, `evidence`,
`coverage`, `uncertainties`, `degradations`, `documents`.

```json
{
  "case_id": "local-transformer",
  "status": "complete",
  "paper_card": {"title": "...", "research_question": {"status": "reported", "text": "...",
                 "evidence": [{"locator": "p2:b2", "page": 2, "quote": "..."}]}, "...": "..."},
  "section_notes": [{"heading": "3.2 Attention", "locator": "p3:b7", "level": 2,
                     "role": "method", "summary": "...", "evidence": ["..."], "locators": ["p3:b7", "p4:b2"]}],
  "knowledge_items": [{"id": "k01", "kind": "concept", "term": "BERT", "aliases": ["..."],
                       "definition": "...", "locator": "p1:b2", "quote": "..."}],
  "evidence": [{"id": "e001", "locator": "p2:b2", "page": 2, "quote": "...", "used_by": ["card.research_question"]}],
  "status": "complete",
  "uncertainties": ["..."],
  "submission_meta": {
    "case_id": "...", "status": "complete",
    "status_reason": "all required outputs produced; not stated by the paper and recorded as not_reported: limitations; 1 information gap(s) listed in degradations (do not downgrade the run)",
    "version": "2.0.0",
    "sources": [{"path": "paper.pdf", "kind": "pdf", "pages": 15, "backend": "pymupdf", "sha256": "..."}],
    "degradations": [{"kind": "not_reported", "severity": "info", "field": "limitations",
                      "detail": "the paper does not state this field; searched: no explicit limitation/future-work sentence was found"}],
    "coverage": {"sections_main": 23, "sections_noted": 23, "anchors_checked": 81, "anchor_hit_rate": 1.0, "...": "..."},
    "anchor_check": {"checked": 81, "ok": 81, "failed": 0, "hit_rate": 1.0, "pass": true},
    "contract_shape": "json-schema", "contract_warnings": [],
    "run": {"started_at": "...", "elapsed_s": 0.7, "materials_seen": ["paper.pdf"]}
  }
}
```

### Degradation severities
- `info` — information gaps and what the parser deliberately excluded: `not_reported`
  fields, pages without a text layer, degraded section detection, rejected heading
  candidates (`headings_rejected`), table rows removed from the prose
  (`table_blocks_excluded`, `table_rows_excluded`), captions excluded
  (`captions_excluded`), and footnotes/margin/licence lines excluded
  (`boilerplate_excluded`). They are listed for the reviewer, do **not** downgrade the
  run, and nothing is dropped silently.
- `blocking` — `material_unreadable`. With a blocking gap the run is `failed`.

`validate_result` enforces: `case_id` present and matching; every contract field
present with a compatible type; `complete` has no null required field and no blocking
degradation; every quote verifies (counted once per unique locator+quote, the same
number `run` reports); every locator parses and exists; the reference-region flag
agrees with the parsed sections. Its `verification_scope` states what is out of scope:
layout correctness, semantic completeness, OCR and table extraction.

## 4. Section notes

`{id, number, title, heading, level, role, region, locator, page, paragraphs,
note_status, purpose, methods, results, conclusion, *_basis, key_points, evidence,
locators}`. `role` comes from the heading (abstract, introduction, related_work,
background, data, method, experiment, results, discussion, conclusion, limitation,
references, appendix, other) and is inherited by subsections whose heading says
nothing. Regions `references` and `appendix` are excluded from body notes but counted
in coverage. A heading with no extractable paragraph is `empty_section` with a `note`.

## 5. Knowledge items

`{id, kind, term, canonical, aliases, definition, value, locator, page, quote,
confidence}` with kinds `concept` (acronyms with the long form as alias, defined
terms), `method`, `parameter`, `metric`, `dataset`, `claim`. Normalisation is
conservative: lowercase, whitespace collapsed, wrapping punctuation stripped, plural
"-s" removed only for words longer than four letters. When one term carries two
different definitions, both items are kept and share `conflict_group`; they are never
merged silently.

## 6. output_contract shapes

| Shape | Example |
|---|---|
| JSON Schema | `{"type":"object","properties":{...},"required":[...]}` |
| list of specs | `[{"name":"sections","type":"array"}, "status"]` |
| dict with `fields` | `{"fields":[{"name":"paper_card","type":"object"}]}` |
| name → spec | `{"title":"string","sections":"array"}` |
| absent | default schema is emitted and recorded as `contract_shape: "absent"` |

A contract field is matched to a note view by name, then by description. Object and
array properties are filled by property name (`heading`, `locator`, `quote`, `text`,
`summary`, `evidence`, `term`, `definition`, `kind`, `value`, `page`, `level`,
`status`, ...). Properties with no counterpart are `null`; if the contract marks them
required, a degradation is recorded and `status` becomes `partial`.

## 7. How the notes are made

1. **Read**: a PDF is read with PyMuPDF, pdfplumber or pypdf (first that works); if
   none is importable the bundled standard-library reader (minipdf) is used last.
   Plain text and Markdown are read directly. Lines are re-assembled from span fragments,
   and the body font size is the character-weighted mode.
2. **Reading order**: two-column pages are detected from the two dominant line
   starts; full-width lines (title, wide tables) separate column bands, and each band
   is read left column then right column. Rotated margin labels and running
   headers/footers are dropped.
3. **Blocks**: consecutive lines in the same column are grouped into a paragraph until
   a large vertical gap, a column change, an indented sentence start or a heading.
   Hyphenated line ends are joined. Locators are assigned per page in reading order.
4. **Section tree**: headings come from numbering, known top-level names, font size or
   short bold lines; then `noter.refine` rejects implausible headings (numbers-only,
   prose lines that start with a year, sentence-like text), merges repeated headings,
   separates references/appendix, removes table-like blocks (numeric ≥45%, or ≥30%
   with many short tokens), re-joins paragraphs split across blocks, and attaches the
   next prose block to a heading that has none (flagged `rescued`).
5. **Fields and items**: cue-scored sentence selection with section-role priors, then
   the extractants above; every chosen sentence is copied verbatim.
6. **Evidence**: all quotes are de-duplicated into one index and verified; the result
   is bound to the contract and checked again by `validate_result`.

## 8. Verify a result

```bash
python3 scripts/notes.py validate --case /input/case.json --result /app/output/result.json --parse /app/work/parse
```

Exit 0 means: contract fields present and typed, `case_id` correct, every quote
verbatim at its locator, `complete` honest. The same checks run inside `run` and their
result is written to `validation.json`. `query outline` shows the coverage and the
information gaps without opening the paper.
