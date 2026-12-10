# Measured evaluation (local, reproducible)

> These are **local proxy measurements**, not the official score. The official
> comparison on the three hidden cases is run by the platform. The baseline
> numbers come from independent bare-agent runs (no skill loaded) in this
> project, on the same PDFs, and are reported only to show where the skill adds
> verifiable value.

## Environment and corpus

| Item | Value |
|---|---|
| Python | CPython 3.12.14 (Windows 11), standard library + optional PyMuPDF 1.24.14 |
| Real corpus | `arxiv-1706.03762.pdf` (Attention Is All You Need, 15 pp., single-column arXiv v7) and `arxiv-1810.04805.pdf` (BERT, 16 pp., two-column) — downloaded from arXiv for local testing only, **not shipped** |
| Synthetic corpus | `examples/make_demo_pdf.py` generates a 2-page paper with two columns, a 5×3 booktabs table, a numbered equation, a vector figure, headers/footers and a reference list |
| Abnormal inputs | synthetic textless page, AES-128 encrypted page, zero-byte file, truncated PDF, `.txt` renamed to `.pdf` |
| Harness | `tasks/pa08/tests/run_acceptance.py` (development tool, not shipped) |

## Acceptance metrics (TASK_BRIEF §5.3)

Final run: **ALL_PASS** (`tasks/pa08/tests/results/acceptance.json`).

| # | Metric | Measured | Threshold | Result |
|---|---|---|---|---|
| M1 | Text recall, 10 manually selected sentences (5 per paper, 3+ pages) | **10/10 = 1.00** | ≥ 0.95 | PASS |
| M2 | Reading-order inversions on clean two-column pages (32 paragraphs: pp. 1, 2, 4, 14 of BERT) | **0 inversions**, 4 column switches (left→right per band) | 0 | PASS |
| M3 | Running header/footer leakage into body blocks (1706: venue line + page numbers detected; BERT: none) | **0** | 0 | PASS |
| M4 | Table cells on the synthetic 5×3 booktabs grid; false positives on a prose page | **15/15 cells = 1.00**, **0** false positives; real corpus 4/4 reliable on 1706 and 6/8 on BERT (2 honest caption-only) | ≥ 0.90 / 0 | PASS |
| M5 | Locator recall: every text with a locator re-checked against `evidence.json` | **911/911 = 1.00** (1706 354, BERT 557); 0 malformed locators | ≥ 0.98 | PASS |
| M6 | Honest degradation on 5 abnormal inputs: status partial/failed, degradations non-empty, no invented text | **0 fabricated blocks**, 0 validation violations, all 5 cases honest | 0 | PASS |
| M7 | Stability: 3 runs on the demo, structure hash and result hash (minus timestamps) | **3/3 identical** | 3/3 | PASS |
| M8 | Wall clock of parse + result + validate for the four fixtures | **13–20 s total** (demo 0.7–1.1, plain 0.8–1.3, 1706 4.2–6.6, BERT 7.9–10.8) | ≤ 120 s local guard | PASS |
| M9 | Contract compliance across 7 normalized shapes (list, dict-name-spec, JSON schema, dict-with-fields, nested, absent, Q&A auto+patch) | **0 violations**; auto-answer `complete` and patch override `complete`, 0 anchor mismatches | 0 | PASS |
| M10 | Gain vs bare agent | **5 measured improvements, 0 degradations** | ≥ 2, no regression | PASS |

### v2 regressions (P0-1 / P0-2 / P0-3 / P1-4 / P1-5)

| Check | Measured | Result |
|---|---|---|
| Demo case without a hand-written patch | `answers` auto-filled: `{"answer": "Alpha", "locator": "p2:b4", "excerpt": "| Alpha | 91.2 | 88.5 |"}` | PASS |
| Single status source | top-level == `submission_meta.status`; demo `complete`; unfillable-required case `partial` | PASS |
| Required field missing | status `partial`, validator exit **2** and lists `must_fill_this_field_xyz` | PASS |
| SKILL.md patch example | runs unchanged: 0 anchor mismatches / 0 anchor warnings, status `complete` | PASS |
| Unanswerable question | `answers: null`, `question_unanswered` degradation, status `partial`, validator exit 2 | PASS |
| `python -S` (no third-party libs) | demo parses with bundled `minipdf`, result `complete`, 1 auto answer | PASS |
| Fallback docs | `--case/--input-dir/--parse/--out`, `python3`/`python`, `python -S` all present in SKILL.md | PASS |

## Baseline comparison (proxy)

Two independent bare-agent sessions were asked to parse one paper each with the
same output shape and no skill. They used the same PyMuPDF environment.

| | 1706 (bare) | 1706 (skill) | BERT (bare) | BERT (skill) |
|---|---|---|---|---|
| Wall clock / tool calls | 243 s / 25 | 4–6 s script | 455 s / 34 | 8–12 s script |
| Gold sentences found (5 per paper) | 5/5 | 5/5 | 5/5 | 5/5 |
| Locators whose page actually contains the quoted paragraph | 14/62 = **22.6 %** | **354/354 = 100 %** | not measured (same block-id scheme) | **557/557 = 100 %** |
| Sections | 24 | 26 | 19 | 31 |
| Equations (numbered) | 3 | 5 (3 numbered) | 0 | 2 |
| Table output | 4, no reliability flags | 4/4 reliable + caption | 8, mixed alignment | 8, 6 reliable + 2 honest caption-only |

Honest reading: the bare agents already extract clean prose and even keep the
left-then-right column order, so **raw text recall is parity** (5/5 vs 5/5 on
both papers). The measured gains are in **verifiability** (locators that really
point at the quoted text: 22.6 % → 100 %), **structure completeness** (sections
and appendix coverage; 19 → 31 on BERT) and **equation coverage** (0 → 2 on
BERT, 3 → 5 on 1706). The table result is not a clean win: the bare BERT run
reported 8 tables too, but without reliability flags or caption validation.

## Mechanism evidence (why the gains are attributable)

- **Column ordering**: the same BERT pages read with a plain y-sort produce
  alternating left/right lines (the naive cross-column switch count measured in
  preparation was 75 switches on page 1); the shipped band algorithm measures
  **0 inversions over 32 clean two-column paragraphs**.
- **Default table detection is rejected, not trusted**: on 1706 and BERT the
  parser rejected **19 and 31** backend proposals (whole-page text tables,
  low-numeric-density prose blocks) before keeping 4 and 8; the reasons are in
  `document.table_detection.rejected_candidates`.
- **Header/footer**: on 1706 two repeated groups are moved out of the body
  (conference venue line, page number) and **0** leak into body blocks.
- **Honest degradation**: encrypted → `failed` + `encrypted`; textless page →
  `partial` + `no_text_layer`; zero-byte/truncated/renamed → `failed` with
  `pdf_unreadable`/`no_pages`; **no block text is produced for those pages**.
- **Bundled fallback**: with `--backend minipdf` (no third-party library), the
  layout-level character recall is **99.7 % / 97.4 %** of PyMuPDF and 24/30 /
  20/30 sampled sentences match. It is a fallback for images without PDF
  libraries, not a replacement.
- **Contract handling**: 7 shapes normalize to the same result builder; the
  validator enforces coverage, types, `case_id`, locator existence, verbatim
  anchoring and the "complete ⇒ no degradations" rule.

## Reproduce

```bash
python3 tasks/pa08/tests/run_acceptance.py          # writes tests/results/acceptance.json
python3 tasks/pa08/submission/examples/run_demo.py  # offline demo, no corpus needed
```

`run_acceptance.py` needs the local corpus at `planning/work/corpus/` (not
shipped) and the project virtualenv. The demo needs only CPython.

## Limits

- One case was a single-column arXiv paper; the two-column evidence rests on
  BERT plus the synthetic demo, not on a large multi-column benchmark.
- Tables with merged cells, spanning headers and multi-page continuations are
  flagged but not fully reconstructed; the 2 caption-only BERT tables show the
  honest failure mode.
- Equations are text-layer + `^`/`_` markers; no LaTeX/MathML reconstruction.
- No OCR: scanned pages degrade with `no_text_layer`.
- The bare-agent comparison is a local proxy, not the official score.
