# pdflit schema reference

## 1. Locators

One canonical pointer: `p<page>:b<block>`, optionally with a character range
`p<page>:b<block>:c<start>-<end>`.

- `page` is 1-based and counts from the first page of the source PDF.
- `block` is 1-based **within that page** and follows reading order
  (headers first, then body, tables/equations/figures in place, footers last).
- The block id is produced from the block's own coordinates, not from a
  heuristic page estimate; `parse/evidence.json` maps every locator back to the
  verbatim text it came from, so a locator can always be re-checked.
- `validate_result.py` parses every locator it sees and verifies the text next
  to it is a normalized substring of the evidence block.

## 2. `parse_pack.json`

```jsonc
{
  "schema": "pdflit.parse.v1",
  "status": "complete | partial | failed",
  "input": {"path": "...", "sha256": "...", "bytes": 123, "pdfs": ["..."]},
  "backend": {"name": "pymupdf|pdfplumber|pypdf|minipdf", "version": "...",
              "attempts": [...], "body_size": 10.0, "global_columns": {...}},
  "document": {
    "n_pages": 15,
    "page_sizes": [[612.0, 792.0], ...],
    "encrypted": false,
    "metadata": {
      "title": "...", "authors": ["..."], "authors_raw": "...",
      "affiliations": ["..."], "abstract": "...", "keywords": ["..."],
      "identifiers": {"arxiv": "...", "doi": "..."},
      "page_size": [612.0, 792.0], "pdf_info": {"...": "..."}
    },
    "outline": [{"heading": "...", "level": 1, "locator": "...", "children": []}],
    "sections": [{"heading": "...", "title": "...", "level": 1, "number": "3.2",
                  "locator": "p4:b5", "parent": "...",
                  "paragraphs": [{"text": "...", "locator": "p4:b6"}]}],
    "tables": [{"caption": "...", "locator": "p6:b3", "bbox": [...],
                "rows": [["Model", "Accuracy", "F1"], ...],
                "n_rows": 6, "n_cols": 4, "reliable": true,
                "method": "band:booktabs+alignment", "confidence": 0.83,
                "uncertainties": [], "merged_from": []}],
    "figures": [{"label": "Figure 1", "caption": "...", "locator": "p3:b1",
                 "page": 3, "bbox": [...], "kind": "raster|caption-only",
                 "uncertainties": []}],
    "equations": [{"locator": "p4:b7", "page": 4, "number": "1",
                   "text": "Attention(Q, K, V ) = softmax(QK^T )V √d_k",
                   "text_raw": "Attention(Q, K, V ) = softmax(QKT )V √dk",
                   "method": "...", "uncertainties": []}],
    "references": [{"index": "[1]", "raw": "...", "text": "[1] ...",
                    "year": "2017", "locator": "p10:b9"}],
    "footnotes": [{"locator": "...", "page": 1, "text": "..."}],
    "headers_footers": [{"kind": "header|footer", "text": "...",
                         "pages": [1, 2], "locators": ["p1:b1", "p2:b1"]}],
    "stats": {"n_pages": 15, "characters": 38522, "textless_pages": [],
              "backend": "...", "n_tables": 4, "n_figures": 5,
              "n_equations": 3, "n_references": 40, "n_footnotes": 14,
              "n_blocks": 189},
    "warnings": []
  },
  "blocks": [{"locator": "p4:b6", "page": 4, "block": 6,
              "kind": "title|front|heading|paragraph|caption|equation|reference|table|footnote|header|footer|rotated|marginal",
              "text": "...", "bbox": [x0, y0, x1, y1], "column": -1|0|1,
              "section": "3.2 Attention", "level": 2, "extra": {...}}],
  "degradations": [{"kind": "...", "detail": "...", "pages": [1], "locators": [...]}],
  "timing": {"elapsed_seconds": 3.55}
}
```

`parse/evidence.json` is `{locator: {page, kind, text, bbox, text_raw?}}` for
every block; `text_raw` exists for equations (the marker-free rendering).

## 3. `result.json` (dynamic contract)

The top level is **defined by the case**, not by this skill:

- every field of `case.json["output_contract"]` appears with the contract's own
  name (nested objects are preserved; array-of-object items are projected to the
  requested keys);
- `case_id` is always present at the top level;
- a top-level `status` is always present and is **the same value** as
  `submission_meta.status` (one truth source; there is no second status);
- case questions are auto-answered when the contract asks for them, as
  `[{"question", "answer", "locator", "excerpt"}]`; the answer is a verbatim
  fragment of the evidence block (table cell / sentence), and matching failure
  leaves `answers: null` + a `question_unanswered` degradation;
- extra supported keys are only added when the case asks for them or the agent
  patches them;
- `submission_meta` holds:

```jsonc
{
  "case_id": "...",
  "status": "complete | partial | failed",
  "sources": [{"locator": "p3:b2", "page": 3, "kind": "paragraph", "excerpt": "..."}],
  "degradations": [{"kind": "unreliable_tables", "count": 2, "locators": [...]},
                   {"kind": "required_field_unfilled", "field": "answers", "detail": "..."}],
  "contract": {"shape": "json-schema", "fields": ["metadata", "sections"],
               "unfilled": [], "required_missing": [], "patched": ["answers"], "warnings": []},
  "run": {"generated_at": "...", "generator": "pdflit make_result",
          "backend": "pymupdf", "backend_version": "1.24.14", "documents": 1},
  "integrity": {"sha256": "...", "source_pages": 15}
}
```

When the contract is absent, the canonical document object is emitted
(`title`, `authors`, `abstract`, `sections`, `tables`, `figures`, `equations`,
`references`, `blocks`, `stats`) and the absence is recorded.

Status rule: `failed` if the PDF could not be read; otherwise `complete` only
when every required contract field is non-null **and** there is no degradation;
otherwise `partial`. `--status` can downgrade but never upgrade past this rule.
The same computed status is written to the top level and to
`submission_meta.status`; `validate_result.py` treats a mismatch or an empty
required field as a failure (exit non-zero).

## 4. Degradation kinds

| kind | meaning |
|---|---|
| `pdf_unreadable` | open/parse failed (corrupt, truncated, zero-byte, renamed file) |
| `no_pages` | file opened but no page could be read |
| `encrypted` | encrypted PDF, no password available |
| `no_text_layer` | page(s) have no text layer (scanned); no text guessed |
| `no_backend` | none of the backends could open the file |
| `no_pdf_found` | the case references no readable PDF |
| `unreliable_tables` | table recovered but structure check failed (rows kept, flagged) |
| `equation_symbols_uncertain` | missing glyphs / empty equation text layer |
| `contract_field_unfilled` | optional contract field the parser cannot map (null + hint) |
| `required_field_unfilled` | required contract field is null/empty; status cannot be complete |
| `question_unanswered` | a case question had no evidence-backed answer (answers keeps only answered items, or null) |
| `no_case_questions` | the contract asks for answers but case.json contains no question text |
| `anchor_mismatch` | a locator-backed value is not verbatim in its source block; status is forced to partial |
| `multiple_pdfs` | more than one PDF; the first is primary, others under `documents` |
| `page_warnings` | backend-level extraction warnings (kept verbatim) |

## 5. Answers and patches

- Auto-answer: questions are extracted from `task` / `prompt` / `question(s)`
  fields in `case.json`; a table question ("which model has the highest
  Accuracy in Table 1?") is answered from the table cells (max/min/entity),
  otherwise the best-matching source sentence is used. Every answer carries
  `locator` and a verbatim `excerpt`.
- Patch: `--patch patch.json` remains an **optional override**. If a patch item
  carries `excerpt`, that excerpt is the anchored evidence and a
  natural-language `answer` next to it is allowed. Without `excerpt`, every text
  field is checked verbatim; a mismatch is recorded in
  `submission_meta.degradations` and the status becomes `partial`.

## 6. Query helpers

`scripts/query.py` reads the parse pack only (no PDF re-parse):

| command | output |
|---|---|
| `outline` | title, page count, section tree, table/figure/equation counts |
| `search "term"` | matching blocks with locator + snippet + section |
| `section p3:b12` | the section containing that locator, paragraph by paragraph |
| `page 3` | every block on page 3 |
| `blocks` | all blocks, one line each |
| `stats` | document statistics + degradations |
