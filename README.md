# Bohrium × BISTU Campus Challenge — Research Skills

Reusable Skills submitted to the **Bohrium Campus Challenge · BISTU station (Period 1)**,
"AI for Literature Reading and Academic Writing" track.

Each directory is one competition submission: a `SKILL.md` plus the text resources the
Agent needs at run time (scripts, references, examples). Everything here is plain UTF-8
text and runs offline with the Python standard library unless a directory says otherwise.

| Directory | Challenge | Challenge ID | What it does |
|---|---|---|---|
| [`pa08-research-pdf-parsing/`](pa08-research-pdf-parsing/) | 文献文档解析 (Reading 01 · Research PDF Parsing) | `product-arena-08-3027d350` | Parses a real research PDF into structured, page-addressable results: reading order across columns, header/footer removal, tables with cell ownership, formula/character fidelity, `p<page>:b<block>` locators, and honest degradation when a page cannot be read. |
| [`pa09-nanopublication/`](pa09-nanopublication/) | Nanopublication (Reading 14) | `product-arena-09-0e8befd4` | Splits paper text into individual checkable assertions, binds each to a minimal verbatim evidence span with a locator, and exports a machine-readable structure that validates against the Skill's own JSON Schema. |
| [`pa01-research-paper-translation/`](pa01-research-paper-translation/) | 文献翻译 (Reading 03 · Research Paper Translation) | `product-arena-01-5a9928c1` | Turns translation into a checkable structure: paragraph blocks with `p<page>:b<block>` locators, a locked glossary injected per batch, placeholder protection for citations/formulas/numbers with three independent post-hoc audits, and a contract-driven bilingual output that degrades honestly. |
| [`pa06-structured-reading-notes/`](pa06-structured-reading-notes/) | 文献总结与结构化笔记 (Reading 10) | `product-arena-06-6d8cf72b` | One command turns a paper into section-aligned notes with six fixed fields, a `p<page>:b<block>` anchor behind every claim, and an honest split between "material gap" (`not_reported`) and "task incomplete" (`partial`). Ships a stdlib-only PDF reader so it still runs when no PDF library is installed. |
| [`pa10-knowledge-graph/`](pa10-knowledge-graph/) | 文献知识图谱构建 (Reading 15 · Knowledge Graphs) | `product-arena-10-760d1a0b` | Builds one queryable cross-paper graph from two papers: entity/relation extraction with verbatim anchors, deliberately-kept cross-paper conflicts, at least three real queries with their results, and a stdlib-only PDF reader so it still runs with no PDF library installed. |

## How to verify a Skill in 3 minutes

Everything here runs offline on the Python standard library — no API key, no network, no
third-party PDF library. Copy one directory to `/skills/weekly-skill` (or any local path),
then run its one command against the synthetic case shipped in that directory:

| Skill | Smoke command (from the skill directory) | Then check |
|---|---|---|
| `pa01-research-paper-translation` | `python scripts/tl.py prepare --case examples/synthetic_case.json --work /tmp/w --out /tmp/o` | `python scripts/tl.py validate --work /tmp/w --out /tmp/o` exits 0 |
| `pa06-structured-reading-notes` | `python scripts/notes.py run --case examples/case.example.json --out /tmp/o --work /tmp/w` | `result.json` has `case_id`, the six note fields, and `submission_meta.status` |
| `pa08-research-pdf-parsing` | `python scripts/parse_pdf.py --pdf <any.pdf> --out /tmp/parse` | parsed blocks carry `p<page>:b<block>` locators; re-quoting a block finds it in the PDF |
| `pa09-nanopublication` | `python scripts/nano.py all --case examples/synthetic_case.json --work /tmp/w --out /tmp/o` | `python scripts/nano.py selfcheck --case examples/synthetic_case.json --work /tmp/w --out /tmp/o` exits 0 |
| `pa10-knowledge-graph` | `python scripts/kg.py run --case examples/example_case.json --work /tmp/w --out /tmp/o` | `python scripts/kg.py selfcheck --out /tmp/o` exits 0 |

The synthetic example files are **not** answers to the evaluation cases; they exist so a
reviewer can run the pipeline end to end and inspect the evidence format. Each directory
also ships `references/LIMITS.md` (what the Skill refuses to guess) and, where relevant, a
`SUBMISSION.md` mapping the implementation to the challenge's scoring dimensions.

## Conventions used by the Skills

- **Contract-driven output.** The evaluation platform supplies `output_contract` at run
  time; the Skills normalise several plausible shapes (list / name→type / JSON Schema /
  `fields` / nested `meta`), map by name *and* semantics, and never hardcode field names.
- **Honest degradation.** A field that cannot be produced is written as `null` and listed
  in `submission_meta.degradations`; `status = complete` is refused when any degradation
  exists. Unreadable input (encrypted, no text layer, truncated) is reported, never guessed.
- **Evidence, not prose.** Every key result carries a locator that can be re-opened and
  re-checked against the source, and a validator re-checks that the quoted text is really
  there.

## Not included

- Evaluation cases, hidden test data, official scores and the agent session logs are not
  part of these submissions and are not published here.
- Third-party PDFs used during local testing are not redistributed; the Skills'
  examples are synthetic and clearly marked.

## License

MIT — see [LICENSE](LICENSE).
