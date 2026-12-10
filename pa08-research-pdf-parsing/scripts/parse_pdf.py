#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""parse_pdf.py — deterministic entry point of the PDF-reading skill.

    python3 parse_pdf.py --case /input/case.json --out /app/work/parse
    python3 parse_pdf.py --pdf /input/paper.pdf --out /app/work/parse

It locates the source PDF(s) referenced by the case (or given directly), runs
the multi-backend parser, and writes:

    parse_pack.json   full structured parse (blocks, sections, tables, ...)
    evidence.json     locator -> verbatim source text (for self-verification)
    fulltext.md       reading-order text with [p<page>:b<block>] markers
    outline.md        section outline + figure/table index (cheap to read)
    tables.md         table captions and recovered rows
    run.log           backend probe, timings, degradations, warnings

Exit codes: 0 parsed, 2 no PDF found / bad case, 3 PDF unreadable (honest
failure; parse_pack.json still contains status=failed and the reason).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
import time
import traceback
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pdfkit import __version__, backends, layout, structure, tables, util  # noqa: E402


def _a(path: str, default: str = "") -> str:
    return os.path.abspath(path) if path else default


def find_pdfs(case: Dict[str, Any], case_path: str, input_dir: str) -> List[str]:
    found: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, str):
            low = node.lower().strip()
            if low.endswith(".pdf"):
                cand = node
                if not os.path.isabs(cand):
                    base = os.path.dirname(os.path.abspath(case_path))
                    cand = os.path.join(base, cand)
                    if not os.path.exists(cand):
                        cand = os.path.join(input_dir, node)
                if os.path.exists(cand):
                    found.append(os.path.abspath(cand))
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, str) and key.lower() in ("path", "file", "pdf", "source", "material"):
                    walk(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(case)
    if not found and os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            if name.lower().endswith(".pdf"):
                found.append(os.path.abspath(os.path.join(input_dir, name)))
    seen = set()
    out = []
    for p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def build_pack(doc: Any, path: str, info: Dict[str, Any], table_stats: Dict[str, Any],
               t0: float, max_pages: Optional[int]) -> Dict[str, Any]:
    payload = structure.build(doc, info, table_stats["tables"])
    degradations = _degradations(doc, info, payload)
    status = "failed" if doc.error or not doc.pages else ("partial" if degradations else "complete")
    evidence = {}
    for block in payload["blocks"]:
        entry = {
            "page": block["page"],
            "kind": block["kind"],
            "text": block["text"],
            "bbox": block["bbox"],
        }
        if isinstance(block.get("extra"), dict) and block["extra"].get("text_raw"):
            entry["text_raw"] = block["extra"]["text_raw"]
        evidence[block["locator"]] = entry
    pack = {
        "schema": "pdflit.parse.v1",
        "generator": "pdflit %s" % __version__,
        "generated_at": util.now_iso(),
        "status": status,
        "input": {
            "path": path,
            "sha256": doc.sha256 or util.sha256_file(path) if os.path.exists(path) else "",
            "bytes": doc.size_bytes,
            "max_pages": max_pages,
        },
        "backend": {
            "name": doc.backend,
            "version": doc.backend_version,
            "attempts": (doc.probe or {}).get("attempts", []),
            "body_size": info.get("body_size"),
            "global_columns": info.get("global_columns"),
        },
        "document": {
            "n_pages": doc.n_pages,
            "page_sizes": [[round(p.width, 1), round(p.height, 1)] for p in doc.pages],
            "encrypted": bool(doc.encrypted),
            "metadata": payload.get("metadata", {}),
            "outline": payload.get("outline", []),
            "sections": payload.get("sections", []),
            "tables": payload.get("tables", []),
            "figures": payload.get("figures", []),
            "equations": payload.get("equations", []),
            "references": payload.get("references", []),
            "footnotes": payload.get("footnotes", []),
            "headers_footers": payload.get("headers_footers", []),
            "stats": payload.get("stats", {}),
            "warnings": payload.get("warnings", []),
            "table_detection": {
                "n_tables": table_stats.get("n_tables", 0),
                "n_reliable": table_stats.get("n_reliable", 0),
                "rejected_candidates": table_stats.get("rejected_candidates", []),
                "methods": table_stats.get("methods", []),
            },
        },
        "blocks": payload.get("blocks", []),
        "evidence_count": len(evidence),
        "degradations": degradations,
        "timing": {"elapsed_seconds": round(time.time() - t0, 2)},
    }
    return pack, evidence


def _degradations(doc: Any, info: Dict[str, Any], payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if doc.error:
        out.append({"kind": "pdf_unreadable", "detail": doc.error})
    if doc.encrypted:
        out.append({"kind": "encrypted", "detail": "PDF is encrypted; only content readable without a password was parsed"})
    stats = payload.get("stats", {})
    if stats.get("textless_pages"):
        pages = stats["textless_pages"]
        out.append({"kind": "no_text_layer", "pages": pages, "detail":
                    "page(s) %s have no text layer (scanned image?); no text was guessed" % pages})
    if not doc.backend and not doc.error:
        out.append({"kind": "no_backend", "detail": "no PDF backend could open this file"})
    if not doc.pages and not doc.error:
        out.append({"kind": "no_pages", "detail": "the PDF opened but no page could be read (damaged or truncated file)"})
    unreliable = [t for t in payload.get("tables", []) if not t.get("reliable")]
    if unreliable:
        out.append({"kind": "unreliable_tables", "count": len(unreliable),
                    "detail": "table structure flagged unreliable; rows may be misaligned",
                    "locators": [t.get("locator") or "p%d" % t.get("page", 0) for t in unreliable[:8]]})
    eq_bad = [e for e in payload.get("equations", []) if e.get("uncertainties")]
    if eq_bad:
        out.append({"kind": "equation_symbols_uncertain", "count": len(eq_bad),
                    "locators": [e.get("locator") for e in eq_bad[:8]]})
    if stats.get("n_pages", 0) and not payload.get("sections"):
        out.append({"kind": "no_sections", "detail": "no section heading could be identified"})
    if stats.get("n_pages", 0) and not payload.get("references"):
        out.append({"kind": "no_references", "detail": "no reference list could be identified"})
    page_warnings = [w for p in doc.pages for w in p.warnings]
    if page_warnings:
        out.append({"kind": "page_warnings", "detail": "; ".join(page_warnings[:5])})
    return out


def write_markdown(pack: Dict[str, Any], evidence: Dict[str, Any], out_dir: str) -> None:
    d = pack["document"]
    blocks = pack["blocks"]
    lines: List[str] = ["# Parsed text (reading order)", ""]
    meta = d.get("metadata", {})
    lines.append("- title: %s" % (meta.get("title") or "(not recovered)"))
    lines.append("- authors: %s" % (meta.get("authors_raw") or "(not recovered)"))
    lines.append("- pages: %s" % d.get("n_pages"))
    lines.append("- backend: %s %s" % (pack["backend"].get("name"), pack["backend"].get("version")))
    if pack.get("degradations"):
        lines.append("- degradations: " + ", ".join(sorted({str(x.get("kind")) for x in pack["degradations"]})))
    lines.append("")
    current_page = None
    for b in blocks:
        if b["page"] != current_page:
            current_page = b["page"]
            lines.append("")
            lines.append("## Page %d" % current_page)
            lines.append("")
        label = b.get("kind", "body")
        extra = b.get("extra") or {}
        if label == "table":
            lines.append("[%s] (table, reliable=%s)" % (b["locator"], extra.get("reliable")))
        elif label == "heading":
            lines.append("")
            lines.append("[%s] ## %s" % (b["locator"], b["text"]))
        else:
            lines.append("[%s] (%s) %s" % (b["locator"], label, b["text"]))
    util.write_text(os.path.join(out_dir, "fulltext.md"), "\n".join(lines) + "\n")

    outline: List[str] = ["# Outline", ""]
    outline.append("- document: %s pages" % d.get("n_pages"))
    outline.append("- title: %s" % (meta.get("title") or "(not recovered)"))
    outline.append("")
    for sec in d.get("sections", []):
        indent = "  " * max(0, int(sec.get("level", 1)) - 1)
        outline.append("%s- [%s] %s (level %s, %d paragraphs)" % (
            indent, sec.get("locator"), sec.get("heading"), sec.get("level"), len(sec.get("paragraphs") or [])))
    outline.append("")
    outline.append("## Tables")
    for t in d.get("tables", []):
        outline.append("- [%s] %s | %dx%d reliable=%s method=%s" % (
            t.get("locator"), (t.get("caption") or "(no caption)")[:120],
            t.get("n_rows"), t.get("n_cols"), t.get("reliable"), t.get("method")))
    outline.append("")
    outline.append("## Figures")
    for f in d.get("figures", []):
        outline.append("- [%s] %s %s" % (f.get("locator") or "-", f.get("label") or "",
                                         (f.get("caption") or "")[:120]))
    outline.append("")
    outline.append("## Equations")
    for e in d.get("equations", []):
        outline.append("- [%s] (%s) %s" % (e.get("locator"), e.get("number") or "-", (e.get("text") or "")[:80]))
    outline.append("")
    outline.append("## References: %d entries" % len(d.get("references", [])))
    for r in d.get("references", [])[:5]:
        outline.append("- [%s] %s" % (r.get("locator"), (r.get("text") or "")[:100]))
    util.write_text(os.path.join(out_dir, "outline.md"), "\n".join(outline) + "\n")

    tlines: List[str] = ["# Tables", ""]
    for t in d.get("tables", []):
        tlines.append("## [%s] %s" % (t.get("locator"), t.get("caption") or "(no caption)"))
        tlines.append("")
        tlines.append("reliable=%s method=%s rows=%s cols=%s" % (t.get("reliable"), t.get("method"),
                                                                  t.get("n_rows"), t.get("n_cols")))
        for row in t.get("rows", []):
            tlines.append("| " + " | ".join(row) + " |")
        tlines.append("")
    util.write_text(os.path.join(out_dir, "tables.md"), "\n".join(tlines) + "\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Parse a scientific PDF into a locatable structure.")
    parser.add_argument("--pdf", default="", help="explicit PDF path (otherwise discovered from --case)")
    parser.add_argument("--case", default="/input/case.json", help="case.json path")
    parser.add_argument("--input-dir", default="/input", help="directory holding case material")
    parser.add_argument("--out", default="/app/work/parse", help="output directory")
    parser.add_argument("--backend", default="auto", choices=["auto", "pymupdf", "pdfplumber", "pypdf", "minipdf"])
    parser.add_argument("--max-pages", type=int, default=0, help="limit pages (0 = all)")
    parser.add_argument("--no-minipdf", action="store_true", help="do not fall back to the bundled parser")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    t0 = time.time()
    out_dir = _a(args.out)
    os.makedirs(out_dir, exist_ok=True)
    case: Dict[str, Any] = {}
    case_path = _a(args.case)
    if os.path.exists(case_path):
        case = util.read_json(case_path, {}) or {}
    input_dir = _a(args.input_dir)
    pdfs: List[str] = []
    if args.pdf:
        pdfs = [os.path.abspath(args.pdf)]
    else:
        pdfs = find_pdfs(case, case_path, input_dir)
    probe = backends.probe()
    log: List[str] = ["pdflit parse_pdf %s" % __version__, "started: %s" % util.now_iso()]
    log.append("case: %s exists=%s" % (case_path, os.path.exists(case_path)))
    log.append("python: %s" % probe["python"])
    for name, info in probe["backends"].items():
        log.append("backend %-10s available=%s version=%s error=%s" % (
            name, info["available"], info["version"], info["error"]))

    if not pdfs:
        pack = {
            "schema": "pdflit.parse.v1", "generator": "pdflit %s" % __version__,
            "generated_at": util.now_iso(), "status": "failed", "input": {},
            "backend": {"probe": probe}, "document": {}, "blocks": [],
            "degradations": [{"kind": "no_pdf_found", "detail":
                              "no .pdf referenced by case.json and none in the input directory"}],
            "timing": {"elapsed_seconds": round(time.time() - t0, 2)},
        }
        util.write_json(os.path.join(out_dir, "parse_pack.json"), pack)
        util.write_json(os.path.join(out_dir, "evidence.json"), {})
        util.write_text(os.path.join(out_dir, "run.log"), "\n".join(log + ["ERROR: no PDF found"]) + "\n")
        if not args.quiet:
            print(json.dumps({"ok": False, "status": "failed", "reason": "no_pdf_found", "out": out_dir}))
        return 2

    documents = []
    first_pack = None
    for idx, path in enumerate(pdfs):
        log.append("parsing: %s" % path)
        try:
            doc = backends.open_document(path, backend=args.backend, max_pages=args.max_pages or None,
                                         allow_minipdf=not args.no_minipdf)
        except Exception as exc:  # noqa: BLE001
            log.append("FATAL %s: %s\n%s" % (type(exc).__name__, exc, traceback.format_exc(limit=4)))
            doc = None
        if doc is None:
            doc = _failed_doc(path, "backend raised: %s" % exc)
        info = {"body_size": 10.0, "warnings": []}
        table_stats = {"tables": [], "n_tables": 0, "n_reliable": 0, "rejected_candidates": []}
        try:
            if doc.pages and not doc.error:
                doc.sha256 = util.sha256_file(path)
                info = layout.analyze(doc)
                tbls, tstats = tables.detect(doc, float(info.get("body_size") or 10.0))
                table_stats = dict(tstats)
                table_stats["tables"] = tbls
            pack, evidence = build_pack(doc, path, info, table_stats, t0, args.max_pages or None)
        except Exception as exc:  # noqa: BLE001
            log.append("FATAL analysis %s: %s\n%s" % (type(exc).__name__, exc, traceback.format_exc(limit=6)))
            pack, evidence = _failure_pack(path, "analysis error: %s: %s" % (type(exc).__name__, exc)), {}
        pack["input"]["path"] = path
        pack["backend"]["probe"] = probe
        pack["document"]["source_filename"] = os.path.basename(path)
        documents.append({"pack": pack, "evidence": evidence})
        if idx == 0:
            first_pack = pack
        log.append("  backend=%s pages=%s status=%s blocks=%s tables=%s sections=%s refs=%s elapsed=%.2fs" % (
            pack["backend"].get("name"), pack["document"].get("n_pages"), pack.get("status"),
            len(pack.get("blocks", [])), len(pack["document"].get("tables", [])),
            len(pack["document"].get("sections", [])), len(pack["document"].get("references", [])),
            time.time() - t0))

    primary = documents[0]["pack"]
    primary["documents"] = [d["pack"] for d in documents[1:]] if len(documents) > 1 else []
    primary["input"]["pdf_count"] = len(pdfs)
    primary["input"]["pdfs"] = pdfs
    if len(documents) > 1:
        primary["degradations"] = list(primary.get("degradations") or [])
        primary["degradations"].append({"kind": "multiple_pdfs", "count": len(pdfs),
                                        "detail": "first PDF is the primary document; the rest are under `documents`"})
        if primary.get("status") == "complete":
            primary["status"] = "partial"
    util.write_json(os.path.join(out_dir, "parse_pack.json"), primary)
    evidence = documents[0]["evidence"]
    util.write_json(os.path.join(out_dir, "evidence.json"), evidence)
    write_markdown(primary, evidence, out_dir)
    log.append("status=%s degradation_kinds=%s" % (
        primary.get("status"), sorted({str(d.get("kind")) for d in primary.get("degradations", [])})))
    log.append("elapsed: %.2fs" % (time.time() - t0))
    util.write_text(os.path.join(out_dir, "run.log"), "\n".join(log) + "\n")

    if not args.quiet:
        summary = {
            "ok": primary.get("status") in ("complete", "partial"),
            "status": primary.get("status"),
            "backend": primary["backend"].get("name"),
            "pages": primary["document"].get("n_pages"),
            "blocks": len(primary.get("blocks", [])),
            "tables": len(primary["document"].get("tables", [])),
            "sections": len(primary["document"].get("sections", [])),
            "references": len(primary["document"].get("references", [])),
            "degradations": [str(d.get("kind")) for d in primary.get("degradations", [])],
            "out": out_dir,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
        print(json.dumps(summary, ensure_ascii=False))
    return 0 if primary.get("status") in ("complete", "partial") else 3


def _failed_doc(path: str, reason: str) -> Any:
    from pdfkit.model import Document

    doc = Document(path=path, error=reason)
    return doc


def _failure_pack(path: str, reason: str) -> Dict[str, Any]:
    return {
        "schema": "pdflit.parse.v1", "generator": "pdflit %s" % __version__,
        "generated_at": util.now_iso(), "status": "failed", "input": {"path": path},
        "backend": {}, "document": {}, "blocks": [],
        "degradations": [{"kind": "parse_error", "detail": reason}], "timing": {},
    }


if __name__ == "__main__":
    sys.exit(main())
