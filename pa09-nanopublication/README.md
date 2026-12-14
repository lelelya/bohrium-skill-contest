# nanopublication

Turns a research paper into **atomic, individually checkable assertions**: every assertion
binds a minimal verbatim evidence span plus a `p<page>:b<block>:c<chars>` locator and real
source metadata (title, authors, year, identifiers where the material supplies them), and
the deliverable is written to the case's dynamic `output_contract`.

## Install and run

Copy this directory to `/skills/weekly-skill` (the harness does this for you), then:

```bash
python3 /skills/weekly-skill/scripts/nano.py all --case /input/case.json --work /app/work --out /app/output
python3 /skills/weekly-skill/scripts/nano.py selfcheck --case /input/case.json --work /app/work --out /app/output
```

- **`all` is the whole task.** One command produces every deliverable; no manual review step
  is required and no other file needs to be read first.
- `selfcheck` exits 0 when contract fields are complete, records validate against the
  shipped JSON Schema, and every evidence locator re-resolves to its quoted text.
- Optional: `nano.py probe` prints the runtime (available PDF backends, writable paths).

PDF parsing falls back to the vendored pure-Python reader in `scripts/pdfmini/`, so
**no third-party PDF library is required**; encrypted or textless PDFs are reported in
`degradations` rather than guessed at.

## Outputs (`/app/output/`)

`result.json` (contract fields + `case_id` + `submission_meta` with status / sources /
degradations / run / contract mapping), the assertion and evidence audit files, and a
run-log `README.md`.

## Limits

See `references/LIMITS.md`; field dictionary in `references/FIELDS.md`, judgement rules in
`references/RULES.md`, mapping to the challenge rubric in `references/RUBRIC_MAP.md`.

## License

MIT — see the repository [LICENSE](../../LICENSE).
