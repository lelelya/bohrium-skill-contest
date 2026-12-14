# research-paper-translation

Translates a real research paper (PDF or text) into a **checkable** bilingual result: one
source paragraph maps to one translated paragraph with a `p<page>:b<block>` anchor, a locked
glossary applied per batch, and placeholder protection for citations, formulas and numbers
that is re-audited after translation. Anything the Skill cannot translate faithfully is
marked `needs_review` with a reason instead of being invented.

## Install and run

Copy this directory to `/skills/weekly-skill` (the harness does this for you), then:

```bash
PY=python3   # or python
SKILL=/skills/weekly-skill

# 1) machine prep: parse the material, pick paragraphs, write a complete partial result.json
$PY $SKILL/scripts/tl.py prepare --case /input/case.json --work /app/work/tl --out /app/output

# 2) agent step: fill the glossary (one term per source -> one target), translate each batch
# 3) checkpoint after each batch, then finalise and validate
$PY $SKILL/scripts/tl.py checkpoint --work /app/work/tl --out /app/output
$PY $SKILL/scripts/tl.py final --case /input/case.json --work /app/work/tl --out /app/output
$PY $SKILL/scripts/tl.py validate --work /app/work/tl --out /app/output   # exit 0 = deliverable OK
```

`prepare`, `checkpoint`, `final` and `validate` are deterministic and need no model calls or
network; translating the text is the Agent's semantic work. PDF parsing uses the vendored
pure-Python engine in `scripts/pdfkit/`, so **no third-party PDF library is required**.
`probe` prints the runtime (Python version, available PDF backends, writable paths).

## Outputs (`/app/output/`)

`result.json` (contract-shaped: every declared field + `case_id` + `submission_meta`),
`bilingual.md`, `glossary.json`, `blocks.json`, `verification.json`, `needs_review.md`, and a
run-log `README.md`.

## Limits

See `references/LIMITS.md`; rules in `references/RULES.md`, field dictionary in
`references/FIELDS.md`, evaluation mapping in `references/RUBRIC_MAP.md`.

## License

MIT — see the repository [LICENSE](../../LICENSE).
