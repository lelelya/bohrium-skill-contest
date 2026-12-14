# cross-paper-knowledge-graph

Builds **one evidence-bound, queryable knowledge graph** from the two papers a case
supplies: entities and relations anchored to verbatim spans and JATS paragraph locators,
cross-paper conflicts deliberately kept rather than averaged away, and at least three real
queries executed with their results and evidence.

## Install and run

Copy this directory to `/skills/weekly-skill` (the harness does this for you), then:

```bash
python3 /skills/weekly-skill/scripts/kg.py run --case /input/case.json --work /app/work --out /app/output
python3 /skills/weekly-skill/scripts/kg.py selfcheck --out /app/output   # exit 0 = evidence and contract both pass
```

- **`run` is the whole task**: it reads the material files, extracts entities/relations,
  aligns the two papers, executes the queries and writes the contract-shaped result.
- `probe --case /input/case.json` prints what the runtime sees before a run.
- PDF parsing falls back to the vendored pure-Python reader in `scripts/pdfmini/`, so
  **no third-party PDF library is required**.

## Outputs (`/app/output/`)

`result.json` (every `output_contract` field + `case_id` + `status`, with `submission_meta`
carrying sources / degradations / material gaps / contract mapping), the graph artefacts
(nodes, edges, evidence, queries), and a run-log `README.md`.

`status` is honest: `complete` only when both papers are readable, every contract field is
filled, every locator resolves and at least three queries ran; otherwise `partial` with the
reasons in `degradations`.

## Limits

See `references/LIMITS.md`; schema in `references/SCHEMA.md`, rules in `references/RULES.md`,
queries in `references/QUERIES.md`. This Skill does not emit PDF page numbers and does not
call its own paragraph numbering a page number.

## License

MIT — see the repository [LICENSE](../../LICENSE).
