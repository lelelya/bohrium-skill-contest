#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_result.py — turn parse_pack.json into the case's dynamic result.json.

    python3 make_result.py --case /input/case.json --parse /app/work/parse \
                           --out /app/output/result.json

Contract-driven: every field of `case.json["output_contract"]` is filled from
the parsed document by semantic matching; fields that cannot be mapped stay
null and are listed in `contract_report.json` so the agent can patch them with
`--patch patch.json` (again, never invented).

Outputs next to result.json:
  contract_report.json  field-by-field fill status + patch hint
  validation.json       coverage, type, locator and verbatim-anchor checks
  parse/                fulltext.md, outline.md, tables.md, evidence.json
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys

sys.dont_write_bytecode = True
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pdfkit import contract as ckit  # noqa: E402
from pdfkit import util  # noqa: E402


def _load_pack(path: str) -> str:
    if os.path.isdir(path):
        return os.path.join(path, "parse_pack.json")
    return path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Assemble result.json from a parse_pack.")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--parse", default="/app/work/parse")
    parser.add_argument("--out", default="/app/output/result.json")
    parser.add_argument("--patch", default="", help="JSON object {field_path: value}")
    parser.add_argument("--status", default="", choices=["", "complete", "partial", "failed"])
    parser.add_argument("--case-id", default="", help="fallback case id when case.json is absent")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    case_path = os.path.abspath(args.case)
    case: Dict[str, Any] = util.read_json(case_path, {}) or {}
    if args.case_id and not (case.get("case_id") or case.get("id")):
        case["case_id"] = args.case_id
    pack_path = _load_pack(os.path.abspath(args.parse))
    pack = util.read_json(pack_path, {}) or {}
    parse_dir = os.path.dirname(pack_path)
    evidence = util.read_json(os.path.join(parse_dir, "evidence.json"), {}) or {}
    patch: Any = {}
    if args.patch and os.path.exists(args.patch):
        patch = util.read_json(args.patch, {}) or {}

    if not pack:
        pack = {
            "schema": "pdflit.parse.v1", "status": "failed",
            "degradations": [{"kind": "missing_parse_pack",
                              "detail": "parse_pack.json not found at %s" % pack_path}],
            "document": {}, "blocks": [], "backend": {},
        }
    result, report = ckit.build_result(case, pack, evidence, patch, args.status)
    out_path = os.path.abspath(args.out)
    out_dir = os.path.dirname(out_path) or os.getcwd()
    os.makedirs(out_dir, exist_ok=True)
    util.write_json(out_path, result)
    util.write_json(os.path.join(out_dir, "contract_report.json"), report)

    bundle = os.path.join(out_dir, "parse")
    os.makedirs(bundle, exist_ok=True)
    for name in ("fulltext.md", "outline.md", "tables.md", "evidence.json"):
        src = os.path.join(parse_dir, name)
        if os.path.exists(src):
            try:
                shutil.copyfile(src, os.path.join(bundle, name))
            except OSError:
                pass

    validation = ckit.validate_result(result, case, evidence)
    # anchor failures are not cosmetic: record them as degradations and never
    # leave a complete status behind
    mismatches = (validation.get("anchors") or {}).get("mismatches") or []
    if mismatches:
        meta = result.get(ckit.META_KEY) or result.get("_" + ckit.META_KEY) or {}
        degradations = list(meta.get("degradations") or [])
        degradations.append({"kind": "anchor_mismatch", "count": len(mismatches),
                             "fields": [str(m.get("field")) for m in mismatches[:8]],
                             "detail": "some locator-backed values are not verbatim in the source"})
        meta["degradations"] = degradations
        if meta.get("status") == "complete":
            ckit.set_status(result, "partial")
        validation = ckit.validate_result(result, case, evidence)
    if validation.get("coverage", {}).get("required_missing") and \
            (result.get("submission_meta") or {}).get("status") == "complete":
        ckit.set_status(result, "partial")
        validation = ckit.validate_result(result, case, evidence)
    util.write_json(out_path, result)
    util.write_json(os.path.join(out_dir, "validation.json"), validation)

    meta = result.get(ckit.META_KEY) or result.get("_" + ckit.META_KEY) or {}
    if not args.quiet:
        summary = {
            "ok": validation["ok"],
            "status": meta.get("status"),
            "status_consistent": result.get("status") == meta.get("status"),
            "case_id": result.get("case_id"),
            "contract_shape": report.get("contract_shape"),
            "fields_filled": "%s/%s" % (report.get("n_filled"), report.get("n_fields")),
            "unfilled": report.get("unfilled"),
            "required_missing": report.get("required_missing"),
            "anchors": validation.get("anchors"),
            "violations": len(validation["violations"]),
            "warnings": len(validation["warnings"]),
            "out": out_path,
        }
        import json

        print(json.dumps(summary, ensure_ascii=False))
    return 0 if not validation["violations"] else 2


if __name__ == "__main__":
    sys.exit(main())
