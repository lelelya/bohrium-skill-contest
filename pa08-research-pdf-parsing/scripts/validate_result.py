#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_result.py — independent self-check of a result.json.

    python3 validate_result.py --case /input/case.json \
        --result /app/output/result.json --parse /app/work/parse

Checks contract coverage, declared types, case_id, top-level/submission_meta
status consistency, locator syntax, locator existence in evidence.json, and that
every text carrying a locator is a verbatim (normalized) substring of that block.
Exits 0 only when there are no violations **and** no required contract field is
empty; exits 2 otherwise (missing fields are listed explicitly).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pdfkit import contract as ckit  # noqa: E402
from pdfkit import util  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate result.json against case contract + source evidence.")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--result", default="/app/output/result.json")
    parser.add_argument("--parse", default="/app/work/parse")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)

    case = util.read_json(os.path.abspath(args.case), {}) if args.case else {}
    result = util.read_json(os.path.abspath(args.result), {})
    if result is None:
        report = {"ok": False, "violations": [{"code": "result_not_json",
                                               "detail": "cannot read/parse %s" % args.result}],
                  "warnings": [], "coverage": {}, "anchors": {}}
    else:
        parse = os.path.abspath(args.parse)
        pack = util.read_json(os.path.join(parse, "parse_pack.json"), {}) or {}
        evidence = util.read_json(os.path.join(parse, "evidence.json"), {}) or {}
        page_text = {}
        for block in pack.get("blocks") or []:
            page_text.setdefault(int(block.get("page") or 0), []).append(block.get("text") or "")
        page_text = {k: "\n".join(v) for k, v in page_text.items()}
        report = ckit.validate_result(result or {}, case or {}, evidence, page_text)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = report.get("status") if isinstance(report, dict) else ""
        print("result: %s  status=%s  violations=%d  warnings=%d" % (
            "OK" if report.get("ok") else "FAIL", status or "-",
            len(report.get("violations") or []), len(report.get("warnings") or [])))
        for v in report.get("violations") or []:
            print("  VIOLATION %s: %s" % (v.get("code"), v.get("detail")))
        for w in (report.get("warnings") or [])[:20]:
            print("  warning   %s: %s" % (w.get("code"), w.get("detail")))
        cov = report.get("coverage") or {}
        if cov:
            print("coverage: %s/%s fields non-null (required missing: %s)" % (
                cov.get("non_null"), cov.get("contract_fields"), cov.get("required_missing")))
            for field in cov.get("required_missing") or []:
                print("  MISSING required field: %s" % field)
        consistency = report.get("top_level_status") == report.get("status")
        print("status: top-level=%r submission_meta=%r consistent=%s" % (
            report.get("top_level_status"), report.get("status"), consistency))
        anchors = report.get("anchors") or {}
        if anchors:
            print("anchors: %s/%s verbatim, %s locators, %s mismatch(es)" % (
                anchors.get("ok"), anchors.get("checked"), anchors.get("locators"),
                len(anchors.get("mismatches") or [])))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
