#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_demo.py — offline end-to-end demo of the skill on a SYNTHETIC paper.

    python3 examples/run_demo.py

It generates a small two-page PDF (two columns, a 5x3 booktabs table, a numbered
equation, a vector figure, headers/footers, references), parses it, builds
result.json from `case.example.json`, and validates it. The case question is
answered **deterministically** from the parsed table (no hand-written patch),
and the demo checks that the answer carries a locator and a verbatim excerpt.

Nothing here is a formal evaluation case.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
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
    result_path = os.path.join(out_dir, "result.json")
    shutil.copyfile(CASE_EXAMPLE, case)
    for cmd in (
        [sys.executable, MAKE_DEMO, "--out", demo, "--expected", os.path.join(tmp, "expected.json")],
        [sys.executable, os.path.join(SCRIPTS, "parse_pdf.py"), "--case", case,
         "--input-dir", tmp, "--out", parse_dir],
        [sys.executable, os.path.join(SCRIPTS, "make_result.py"), "--case", case,
         "--parse", parse_dir, "--out", result_path],
    ):
        proc = run(cmd, capture_output=True)
        if proc.returncode not in (0, 2):
            print(proc.stdout)
            print(proc.stderr, file=sys.stderr)
            return proc.returncode
    with open(result_path, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    print("\nstatus:", result.get("status"),
          "| meta:", (result.get("submission_meta") or {}).get("status"),
          "| answers:", json.dumps(result.get("answers"), ensure_ascii=False))
    val = run([sys.executable, os.path.join(SCRIPTS, "validate_result.py"), "--case", case,
               "--result", result_path, "--parse", parse_dir, "--json"], capture_output=True)
    report = json.loads(val.stdout)
    answers = result.get("answers") or []
    answer_ok = bool(answers) and all(a.get("locator") and a.get("excerpt") for a in answers)
    status_ok = result.get("status") == (result.get("submission_meta") or {}).get("status")
    print("\nvalidation: violations=%d warnings=%d anchors=%s/%s status=%s" % (
        len(report.get("violations") or []), len(report.get("warnings") or []),
        (report.get("anchors") or {}).get("ok"), (report.get("anchors") or {}).get("checked"),
        report.get("status")))
    print("answer checks: answers=%s locator+excerpt=%s status_consistent=%s" % (
        bool(answers), answer_ok, status_ok))
    print("result.json:", result_path)
    print("example output (synthetic):", os.path.join(HERE, "result.example.json"))
    return 0 if (report.get("ok") and report.get("status") == "complete" and answer_ok and status_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
