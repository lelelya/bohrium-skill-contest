#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_demo.py — offline end-to-end demo of the skill on a SYNTHETIC paper.

    python3 examples/run_demo.py

It generates a small two-page PDF (two columns, a 5x3 booktabs table, a numbered
equation, a vector figure, headers/footers, references), parses it, builds
result.json from `case.example.json`, shows the "unfilled field -> patch" step
for the case question, and finishes with the validator.  Nothing here is a
formal evaluation case.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
MAKE_DEMO = os.path.join(HERE, "make_demo_pdf.py")
CASE_EXAMPLE = os.path.join(HERE, "case.example.json")


def run(cmd, **kwargs):
    print("+ " + " ".join(cmd))
    return subprocess.run(cmd, text=True, encoding="utf-8", **kwargs)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="pdflit-demo-")
    print("workdir:", tmp)
    demo = os.path.join(tmp, "demo.pdf")
    case = os.path.join(tmp, "case.json")
    parse_dir = os.path.join(tmp, "parse")
    out_dir = os.path.join(tmp, "output")
    result = os.path.join(out_dir, "result.json")
    shutil.copyfile(CASE_EXAMPLE, case)
    for cmd in (
        [sys.executable, MAKE_DEMO, "--out", demo, "--expected", os.path.join(tmp, "expected.json")],
        [sys.executable, os.path.join(SCRIPTS, "parse_pdf.py"), "--case", case,
         "--input-dir", tmp, "--out", parse_dir],
        [sys.executable, os.path.join(SCRIPTS, "make_result.py"), "--case", case,
         "--parse", parse_dir, "--out", result],
    ):
        proc = run(cmd, capture_output=True)
        if proc.returncode not in (0, 2):
            print(proc.stdout)
            print(proc.stderr, file=sys.stderr)
            return proc.returncode
    with open(os.path.join(out_dir, "contract_report.json"), "r", encoding="utf-8") as fh:
        report = json.load(fh)
    print("\ncontract:", report["contract_shape"], "| filled %s/%s" % (report["n_filled"], report["n_fields"]),
          "| unfilled:", report["unfilled"])

    # the case-specific question is intentionally not derivable by the parser;
    # the agent answers it from the table (with the table's locator) and re-runs.
    pack_path = os.path.join(parse_dir, "parse_pack.json")
    with open(pack_path, "r", encoding="utf-8") as fh:
        pack = json.load(fh)
    table_locator = ""
    for block in pack.get("blocks") or []:
        if block.get("kind") == "table" and "Alpha" in (block.get("text") or ""):
            table_locator = block["locator"]
            break
    patch = {"answers": [{"question": "Which model has the highest Accuracy in Table 1?",
                          "answer": "Alpha", "locator": table_locator or "p2:b4"}]}
    patch_path = os.path.join(tmp, "patch.json")
    with open(patch_path, "w", encoding="utf-8") as fh:
        json.dump(patch, fh, ensure_ascii=False, indent=2)
    print("\nagent patch:", json.dumps(patch, ensure_ascii=False))
    proc = run([sys.executable, os.path.join(SCRIPTS, "make_result.py"), "--case", case,
                "--parse", parse_dir, "--out", result, "--patch", patch_path],
               capture_output=True)
    print(proc.stdout.strip())
    val = run([sys.executable, os.path.join(SCRIPTS, "validate_result.py"), "--case", case,
               "--result", result, "--parse", parse_dir, "--json"], capture_output=True)
    report = json.loads(val.stdout)
    print("\nvalidation: violations=%d warnings=%d anchors=%s/%s status=%s" % (
        len(report.get("violations") or []), len(report.get("warnings") or []),
        (report.get("anchors") or {}).get("ok"), (report.get("anchors") or {}).get("checked"),
        report.get("status")))
    print("result.json:", result)
    print("example output (synthetic):", os.path.join(HERE, "result.example.json"))
    return 0 if report.get("ok") and report.get("status") == "complete" else 1


if __name__ == "__main__":
    sys.exit(main())
