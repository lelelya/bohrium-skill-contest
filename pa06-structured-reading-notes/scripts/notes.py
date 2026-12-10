"""notes.py — one entry point for pa06 structured reading notes.

    python3 notes.py run       --case /input/case.json --out /app/output [--work /app/work]
    python3 notes.py query     --out /app/output outline|search [...]
    python3 notes.py validate  --case /input/case.json --result /app/output/result.json

`run` is the primary command: it reads the case, produces `result.json` shaped like the
case's output_contract, plus the notes and the evidence/coverage trail. It needs no model
calls. `query` and `validate` are optional inspection commands over the same files.

Completion semantics: an information gap in the paper (a field the paper does not state,
a page without text, a dropped table block) is recorded as a degradation and the field is
`not_reported`; it does NOT downgrade the run. Only a missing required artifact or a
contract field that cannot be filled makes the result `partial`; an unreadable material
makes it `failed`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from noteskit import contract, noter, reader

VERSION = "2.3.0"
TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".text", ".xml", ".html", ".htm", ".json", ".tex"}
ALL_SUFFIXES = TEXT_SUFFIXES | {".pdf"}
FIELDS = ("research_question", "data", "method", "findings", "conclusions", "limitations")


def _looks_like_material(value: str) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if len(text) > 400 or "\n" in text:
        return False
    return os.path.splitext(text.split("?")[0])[1].lower() in ALL_SUFFIXES


def discover_materials(case: Dict[str, Any], case_path: str, explicit: List[str]) -> List[str]:
    found: List[str] = list(explicit or [])
    seen = set(found)

    def walk(value: Any) -> None:
        if isinstance(value, str):
            if _looks_like_material(value) and value not in seen:
                seen.add(value)
                found.append(value.strip())
        elif isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(case)
    case_abs = os.path.abspath(case_path) if case_path else ""
    if not found and case_abs and os.path.isfile(case_abs):
        excluded = {"case.json", "task.md", "readme.md", "instructions.md", "config.json"}
        directories = [os.path.dirname(case_abs)]
        if os.path.isdir("/input"):
            directories.append("/input")
        candidates: List[str] = []
        for directory in directories:
            if not os.path.isdir(directory):
                continue
            for name in sorted(os.listdir(directory)):
                if name.lower() in excluded:
                    continue
                suffix = os.path.splitext(name)[1].lower()
                if suffix == ".pdf" or suffix in (TEXT_SUFFIXES - {".json"}):
                    candidate = os.path.join(directory, name)
                    if os.path.isfile(candidate) and os.path.abspath(candidate) != case_abs:
                        candidates.append(candidate)
        candidates.sort(key=lambda path: (0 if path.lower().endswith(".pdf") else 1, path))
        for candidate in candidates:
            if candidate not in seen:
                seen.add(candidate)
                found.append(candidate)
    return found


def resolve_material(path: str, case_path: str) -> Optional[str]:
    text = path.strip()
    candidates = [text]
    case_dir = os.path.dirname(os.path.abspath(case_path)) if case_path else ""
    if case_dir:
        candidates.extend([os.path.join(case_dir, text), os.path.join(case_dir, os.path.basename(text))])
    candidates.append(os.path.join("/input", os.path.basename(text)))
    if text.startswith("/input/"):
        candidates.append(os.path.join(case_dir or ".", text[len("/input/"):]))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return None


def _metadata(payload: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    meta = dict(payload.get("metadata") or {})
    meta["n_pages"] = info.get("pages") or 0
    meta["backend"] = info.get("backend") or ""
    identifiers = dict(meta.get("identifiers") or {})
    year, source = "", ""
    match = re.match(r"^(\d{2})(\d{2})\.", identifiers.get("arxiv") or "")
    if match:
        yy = int(match.group(1))
        year, source = str(1900 + yy if yy > 90 else 2000 + yy), "arXiv identifier"
    if not year:
        creation = str((meta.get("pdf_info") or {}).get("creationDate") or "")
        found = re.search(r"(19|20)\d{2}", creation)
        if found:
            year, source = found.group(0), "PDF metadata creation date"
    meta["year"], meta["year_source"] = year, source
    body = " ".join(block.get("text") or "" for block in payload.get("blocks") or []
                    if block.get("kind") == "paragraph")
    meta["language"] = noter.language_of(body[:40000])
    return meta


def _empty_card(meta: Dict[str, Any]) -> Dict[str, Any]:
    card = {
        "title": (meta or {}).get("title") or "", "authors": (meta or {}).get("authors") or [],
        "venue": "", "year": (meta or {}).get("year") or "",
        "year_source": (meta or {}).get("year_source") or "",
        "identifiers": (meta or {}).get("identifiers") or {},
        "language": (meta or {}).get("language") or "", "n_pages": (meta or {}).get("n_pages") or 0,
        "abstract": (meta or {}).get("abstract") or "",
        "abstract_locator": (meta or {}).get("abstract_locator") or "",
    }
    for field in FIELDS:
        card[field] = {"status": "not_reported", "text": "", "evidence": [],
                       "searched": {"field": field, "scope": [], "cue_terms": [], "reason": "no readable material"}}
    return card


def _uncertainties(notes: Dict[str, Any], check: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    card = notes.get("card") or {}
    for key, label in (("research_question", "research question"), ("data", "data"), ("method", "method"),
                       ("findings", "findings"), ("conclusions", "conclusions"), ("limitations", "limitations")):
        field = card.get(key) or {}
        if field.get("status") == "not_reported":
            out.append("The paper does not state a %s that could be quoted; the field is not_reported with its search scope." % label)
        elif field.get("status") == "inferred":
            out.append("The %s field is inferred: %s" % (label, field.get("note") or "quoted from another section"))
    coverage = notes.get("coverage") or {}
    if coverage.get("sections_empty"):
        out.append("%d section heading(s) have no extractable body paragraph: %s" % (
            coverage["sections_empty"], ", ".join(coverage.get("missing_sections") or [])[:300]))
    if coverage.get("reference_region_excluded"):
        out.append("Reference-list paragraphs (%d) were located and excluded from the body notes."
                   % coverage.get("reference_entries", 0))
    if coverage.get("dropped_table_rows"):
        out.append("%d table-row-like block(s) were kept out of notes so cell values are not mistaken for prose."
                   % coverage["dropped_table_rows"])
    if check.get("checked"):
        out.append("Quotes were verified against the extracted text layer (hyphenation and ligatures normalised).")
    if card.get("year_source"):
        out.append("Publication year was taken from %s." % card["year_source"])
    if card.get("value_variants"):
        out.append("The paper reports different values for the same metric+dataset; both are kept under value_variants.")
    return out


def build_notes(payload: Optional[Dict[str, Any]], info: Dict[str, Any], case_id: str,
                parse_error: str = "", textless_pages: Optional[List[int]] = None) -> Dict[str, Any]:
    tree = noter.refine(payload) if payload else {
        "sections": [], "main": [], "reference_sections": [], "appendix_sections": [],
        "counts": {}, "degraded": True, "warnings": [],
    }
    meta = _metadata(payload, info) if payload else {}
    candidates = noter.build_candidates(tree["main"]) if tree["main"] else []
    card = noter.build_card(meta, tree["main"], candidates) if tree["main"] else _empty_card(meta)
    sections = noter.build_section_notes(tree["main"], candidates) if tree["main"] else []
    knowledge = noter.build(card, candidates) if candidates else {"items": [], "conflicts": [], "counts": {}}

    gaps: List[Dict[str, Any]] = []
    if parse_error:
        gaps.append({"kind": "material_unreadable", "severity": "blocking", "detail": parse_error})
    for page in textless_pages or []:
        gaps.append({"kind": "no_text_layer", "severity": "info", "page": page,
                     "detail": "page %d has no text layer; it is reported, not OCR-guessed" % page})
    if tree.get("degraded"):
        gaps.append({"kind": "sections_degraded", "severity": "info",
                     "detail": "; ".join(tree.get("warnings") or ["section headings were not recoverable"])})
    for field in FIELDS:
        if (card.get(field) or {}).get("status") == "not_reported":
            searched = (card.get(field) or {}).get("searched") or {}
            gaps.append({"kind": "not_reported", "severity": "info", "field": field,
                         "detail": "the paper does not state this field; searched: %s" % (searched.get("reason") or "")})
    return {
        "version": VERSION, "case_id": case_id, "card": card, "sections": sections,
        "knowledge_items": knowledge.get("items") or [], "knowledge_conflicts": knowledge.get("conflicts") or [],
        "degradations": gaps, "uncertainties": [], "tree": tree, "payload": payload,
        "candidates": candidates, "documents": [info] if info else [],
        "references": _reference_info(tree),
        "run": {"started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "version": VERSION},
    }


def _add_dropped_block_gaps(notes: Dict[str, Any]) -> None:
    stats = ((notes.get("payload") or {}).get("stats") or {})
    gaps = notes.setdefault("degradations", [])
    if stats.get("excluded_boilerplate_lines"):
        gaps.append({"kind": "boilerplate_excluded", "severity": "info",
                     "detail": "%d footnote/margin/licence line(s) kept out of the body text"
                               % stats["excluded_boilerplate_lines"]})
    if stats.get("dropped_captions"):
        gaps.append({"kind": "captions_excluded", "severity": "info",
                     "detail": "%d figure/table caption line(s) treated as structure, not prose"
                               % stats["dropped_captions"]})
    if stats.get("table_lines"):
        sample = (stats.get("table_blocks") or [])[:10]
        gaps.append({"kind": "table_blocks_excluded", "severity": "info",
                     "detail": "%d table line(s) kept out of the body prose" % stats["table_lines"],
                     "locators": sample})
    tree = notes.get("tree") or {}
    refined_rows = tree.get("dropped_table_rows") or []
    if refined_rows:
        gaps.append({"kind": "table_rows_excluded", "severity": "info",
                     "detail": "%d table-like paragraph(s) removed from the prose" % len(refined_rows),
                     "locators": [item.get("locator") for item in refined_rows[:10] if item.get("locator")]})
    dropped = tree.get("dropped_headings") or []
    if dropped:
        gaps.append({"kind": "headings_rejected", "severity": "info",
                     "detail": "%d implausible heading(s) rejected; their text is kept as a paragraph when it is prose"
                               % len(dropped),
                     "locators": [item.get("locator") for item in dropped[:10] if item.get("locator")]})
    rescued = tree.get("rescued_sections") or []
    if rescued:
        gaps.append({"kind": "empty_sections_rescued", "severity": "info",
                     "detail": "%d heading(s) had no paragraph; the next prose block was attached" % len(rescued),
                     "locators": [item.get("locator") for item in rescued[:10] if item.get("locator")]})


def _reference_info(tree: Dict[str, Any]) -> Dict[str, Any]:
    reference_sections = tree.get("reference_sections") or []
    if not reference_sections:
        return {"found": False, "entries": 0, "locator": "", "note": "no references heading was detected"}
    entries = sum(len(section.get("paragraphs") or []) for section in reference_sections)
    return {"found": True, "entries": entries, "locator": reference_sections[0].get("locator") or "",
            "note": "reference list located and excluded from body notes"}


def finalize_notes(notes: Dict[str, Any], blocks: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    notes["evidence"] = noter.collect_evidence(notes)
    check = contract.verify_all(notes["evidence"], blocks)
    notes["anchor_check"] = check
    notes["uncertainties"] = _uncertainties(notes, check)
    notes["coverage"] = noter.coverage_report(tree=notes["tree"], payload=notes["payload"] or {}, card=notes["card"],
                                              sections=notes["sections"], knowledge={"items": notes["knowledge_items"],
                                                                                      "counts": {}, "conflicts": []},
                                              evidence_check=check, documents=notes["documents"],
                                              degradations=notes["degradations"])
    notes["notes_markdown"] = noter.render_notes(notes)
    return notes


def decide_status(notes: Dict[str, Any], contract_report: Dict[str, Any]) -> Tuple[str, str]:
    blocking = [gap for gap in notes.get("degradations") or [] if gap.get("severity") == "blocking"]
    if blocking:
        return "failed", blocking[0].get("detail") or "material could not be read"
    if not notes.get("payload") or (not notes.get("sections") and not (notes.get("card") or {}).get("title")):
        return "failed", "no readable material was found, so no notes could be produced"
    unfilled = [path for path in (contract_report.get("unfilled") or [])]
    if unfilled:
        return "partial", "contract field(s) could not be filled: %s" % ", ".join(unfilled[:6])
    gaps = [gap for gap in notes.get("degradations") or [] if gap.get("severity") == "info"]
    fields = [gap.get("field") for gap in gaps if gap.get("kind") == "not_reported"]
    reason = "all required outputs produced"
    if fields:
        reason += "; not stated by the paper and recorded as not_reported: %s" % ", ".join(filter(None, fields))
    if gaps:
        reason += "; %d information gap(s) listed in degradations (do not downgrade the run)" % len(gaps)
    return "complete", reason


def cmd_run(args: argparse.Namespace) -> int:
    started = time.time()
    case_path = os.path.abspath(args.case) if args.case else ""
    case = reader.read_json(case_path, {}) if case_path and os.path.isfile(case_path) else {}
    case_missing = not bool(case)
    if not isinstance(case, dict):
        case = {}
    case_id = str(case.get("case_id") or case.get("id") or args.case_id or "").strip()
    out_dir = os.path.abspath(args.out)
    work_dir = os.path.abspath(args.work) if args.work else ("/app/work" if os.path.isdir("/app")
                                                             else os.path.join(out_dir, "work"))
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    materials = discover_materials(case, case_path, args.material)
    parsed: List[Dict[str, Any]] = []
    for material in materials:
        resolved = resolve_material(material, case_path)
        if not resolved:
            parsed.append({"ok": False, "basename": material, "error": "material path could not be resolved",
                           "payload": None, "info": {}, "textless_pages": []})
            continue
        result = reader.load_material(resolved, args.backend, args.max_pages)
        result["basename"] = os.path.basename(resolved)
        textless = []
        if result.get("kind") == "pdf" and result.get("info"):
            textless = [page for page in range(1, int(result["info"].get("pages") or 0) + 1)
                        if not any(block.get("page") == page for block in (result.get("payload") or {}).get("blocks", []))]
        result["textless_pages"] = textless if result.get("ok") else []
        parsed.append(result)

    primary = next((item for item in parsed if item.get("ok")), None)
    errors = ["%s: %s" % (item.get("basename"), item.get("error")) for item in parsed if not item.get("ok")]
    if case_missing:
        errors.insert(0, "case.json not found at %s" % (case_path or "(empty)"))
    if primary is None:
        reason = "; ".join(errors) or "no material files were found in the case"
        notes = build_notes(None, {}, case_id, parse_error=reason)
    else:
        notes = build_notes(primary["payload"], primary.get("info") or {}, case_id,
                            textless_pages=primary.get("textless_pages") or [])
    notes["run"]["elapsed_s"] = round(time.time() - started, 2)
    notes["run"]["materials_seen"] = [item.get("basename") for item in parsed]
    notes["run"]["materials_failed"] = errors
    notes["documents"] = [item["info"] for item in parsed if item.get("ok") and item.get("info")]
    blocks = contract.block_index(primary["payload"]) if primary else {}

    notes = finalize_notes(notes, blocks)
    _add_dropped_block_gaps(notes)
    result, contract_report = contract.build_result(case, notes)
    status, reason = decide_status(notes, contract_report)
    if args.status == "partial" and status == "complete":
        status, reason = "partial", "downgraded explicitly by the caller (--status partial)"
    result["status"] = status
    meta = result.get(contract.META_KEY) or {}
    meta["status"] = status
    meta["status_reason"] = reason
    result[contract.META_KEY] = meta
    validation = contract.validate_result(result, case, blocks)
    notes["status"], notes["status_reason"] = status, reason
    notes["notes_markdown"] = noter.render_notes(notes)

    parse_dir = os.path.join(work_dir, "parse")
    os.makedirs(parse_dir, exist_ok=True)
    reader.write_json(os.path.join(parse_dir, "parse_pack.json"), {
        "schema": "pa06.notes.pack.v2", "blocks": (primary["payload"] or {}).get("blocks") if primary else [],
        "sections": (primary["payload"] or {}).get("sections") if primary else [],
        "metadata": (primary["payload"] or {}).get("metadata") if primary else {},
        "stats": (primary["payload"] or {}).get("stats") if primary else {},
        "materials": [item.get("info") for item in parsed if item.get("info")],
        "materials_failed": errors,
    })
    reader.write_json(os.path.join(out_dir, "result.json"), result)
    reader.write_json(os.path.join(out_dir, "evidence.json"),
                      {"anchors": notes.get("evidence") or [], "check": notes.get("anchor_check") or {}})
    reader.write_json(os.path.join(out_dir, "coverage.json"), notes.get("coverage") or {})
    reader.write_json(os.path.join(out_dir, "validation.json"), validation)

    reader.write_text(os.path.join(out_dir, "notes.md"), notes.get("notes_markdown") or "")
    summary = {
        "ok": validation.get("ok"), "status": status, "case_id": notes.get("case_id"),
        "contract_shape": contract_report.get("contract_shape"),
        "fields_filled": "%s/%s" % (contract_report.get("n_filled"), contract_report.get("n_fields")),
        "sections": len(notes.get("sections") or []), "knowledge_items": len(notes.get("knowledge_items") or []),
        "anchors": "%s/%s" % ((validation.get("coverage") or {}).get("anchors_ok"),
                              (validation.get("coverage") or {}).get("anchors_checked")),
        "fields": {field: (notes.get("card", {}).get(field) or {}).get("status") for field in FIELDS},
        "gaps": len(notes.get("degradations") or []), "violations": len(validation.get("violations") or []),
        "elapsed_s": notes["run"].get("elapsed_s"), "out": out_dir,
    }
    if not args.quiet:
        print(json.dumps(summary, ensure_ascii=False))
    return 0 if validation.get("ok") else 2


def resolve_parse_dir(requested: str, result_path: str) -> Tuple[str, List[str]]:
    candidates: List[str] = []
    result_dir = os.path.dirname(os.path.abspath(result_path))
    for candidate in (requested, os.path.join("/app/work", "parse"),
                      os.path.join(result_dir, "work", "parse"), os.path.join(result_dir, "parse"),
                      os.path.join(os.path.dirname(result_dir), "work", "parse")):
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    for candidate in candidates:
        if os.path.isfile(os.path.join(candidate, "parse_pack.json")):
            return candidate, candidates
    return candidates[0] if candidates else requested, candidates


REFERENCE_TITLES = {"references", "bibliography", "works cited", "literature cited"}


def _check_reference_flag(report: Dict[str, Any], result: Dict[str, Any], pack: Dict[str, Any]) -> None:
    headings = [str((section or {}).get("heading") or "").lower().rstrip(" .:")
                for section in (pack or {}).get("sections") or []]
    has_reference_heading = any(heading in REFERENCE_TITLES for heading in headings)
    flag = bool(((result.get("submission_meta") or {}).get("coverage") or {}).get("reference_region_excluded"))
    if has_reference_heading != flag:
        report.setdefault("violations", []).append({
            "code": "reference_region_inconsistent",
            "detail": "pack has reference heading=%s but coverage.reference_region_excluded=%s"
                      % (has_reference_heading, flag)})
        report["ok"] = False


def cmd_validate(args: argparse.Namespace) -> int:
    case = reader.read_json(os.path.abspath(args.case), {}) if args.case else {}
    if not isinstance(case, dict):
        case = {}
    result = reader.read_json(os.path.abspath(args.result), None)
    parse_dir, tried = resolve_parse_dir(os.path.abspath(args.parse) if args.parse else "", args.result)
    pack = reader.read_json(os.path.join(parse_dir, "parse_pack.json"), None)
    blocks = contract.block_index(pack or {})
    if result is None:
        report = {"ok": False, "violations": [{"code": "result_unreadable", "detail": "cannot read %s" % args.result}],
                  "warnings": [], "coverage": {}, "anchors": {}}
    elif pack is None:
        report = {"ok": False, "violations": [{"code": "parse_pack_missing",
                                               "detail": "looked in: %s" % "; ".join(tried)}],
                  "warnings": [], "coverage": {}, "anchors": {}}
    else:
        report = contract.validate_result(result, case, blocks)
        _check_reference_flag(report, result, pack)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        coverage = report.get("coverage") or {}
        anchor_info = report.get("anchors") or {}
        print("result: %s  status=%s  violations=%d  warnings=%d" % (
            "OK" if report.get("ok") else "FAIL", coverage.get("status") or "-",
            len(report.get("violations") or []), len(report.get("warnings") or [])))
        for violation in report.get("violations") or []:
            print("  VIOLATION %s: %s" % (violation.get("code"), violation.get("detail")))
        for warning in (report.get("warnings") or [])[:20]:
            print("  warning   %s: %s" % (warning.get("code"), warning.get("detail")))
        print("contract: %s/%s fields non-null" % (coverage.get("contract_fields_non_null"),
                                                   coverage.get("contract_fields")))
        print("anchors: %s/%s verbatim (hit rate %s)" % (anchor_info.get("ok"), anchor_info.get("checked"),
                                                         anchor_info.get("hit_rate")))
    return 0 if report.get("ok") else 2


def cmd_query(args: argparse.Namespace) -> int:
    out_dir = os.path.abspath(args.out)
    card = reader.read_json(os.path.join(out_dir, "result.json"), {}) or {}
    coverage = reader.read_json(os.path.join(out_dir, "coverage.json"), {}) or {}
    evidence = (reader.read_json(os.path.join(out_dir, "evidence.json"), {}) or {}).get("anchors") or []
    meta = card.get(contract.META_KEY) or {}
    command = args.action
    if command == "outline":
        print("case: %s  status: %s" % (meta.get("case_id") or card.get("case_id") or "-", meta.get("status") or "-"))
        print("reason: %s" % (meta.get("status_reason") or ""))
        print(json.dumps(coverage, ensure_ascii=False, indent=2))
        for gap in meta.get("degradations") or []:
            print("  gap %s/%s: %s" % (gap.get("kind"), gap.get("field") or "-", (gap.get("detail") or "")[:160]))
        return 0
    if command == "search":
        needle = reader.match_norm(args.arg)
        shown = 0
        for item in evidence:
            if needle and needle in reader.match_norm(item.get("quote") or ""):
                print("%s  %s" % (item.get("locator"), (item.get("quote") or "")[:200]))
                shown += 1
                if shown >= args.limit:
                    return 0
        if shown == 0:
            print("no hit for %r" % args.arg)
        return 0
    print("usage: query outline|search")
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Structured reading notes: paper -> contract-shaped notes with evidence.")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="produce notes + result.json for a case")
    run.add_argument("--case", default="/input/case.json")
    run.add_argument("--out", default="/app/output")
    run.add_argument("--work", default="")
    run.add_argument("--material", action="append", default=[])
    run.add_argument("--case-id", default="")
    run.add_argument("--backend", default="auto", choices=["auto", "pymupdf", "pdfplumber", "pypdf", "minipdf"])
    run.add_argument("--max-pages", type=int, default=0)
    run.add_argument("--status", default="", choices=["", "partial"])
    run.add_argument("--quiet", action="store_true")
    validate = sub.add_parser("validate", help="re-check result.json against the parsed blocks")
    validate.add_argument("--case", default="/input/case.json")
    validate.add_argument("--result", default="/app/output/result.json")
    validate.add_argument("--parse", default="/app/work/parse")
    validate.add_argument("--json", action="store_true")
    query = sub.add_parser("query", help="inspect the produced notes")
    query.add_argument("--out", default="/app/output")
    query.add_argument("action", choices=["outline", "search"])
    query.add_argument("arg", nargs="?", default="")
    query.add_argument("--limit", type=int, default=8)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "run"):
        if args.command is None:
            args = parser.parse_args(["run"] + list(argv or []))
        return cmd_run(args)
    if args.command == "validate":
        return cmd_validate(args)
    if args.command == "query":
        return cmd_query(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
