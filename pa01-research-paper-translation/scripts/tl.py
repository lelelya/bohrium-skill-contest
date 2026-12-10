#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tl.py — single entry point for the pa01 research-paper translation skill.

    probe        show the runtime this skill sees (python, pdf backends, paths)
    prepare      material -> locator-addressed blocks, glossary candidates, batches,
                 and a first contract-valid result.json (status=partial)
    status       how many batches are translated so far
    checkpoint   merge whatever exists into result.json (call it often)
    final        final assembly + self-check summary (call it last)
    validate     strict check of the written result.json (non-zero exit on failure)
    selftest     run the packaged synthetic example end to end without a model

Only the Python standard library is required: PDF parsing is done by the vendored
`pdfkit` engine next to this file, which falls back to its own pure-Python reader.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

# keep the shipped package free of __pycache__ (a binary artifact) when it is run in place
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tlbuild  # noqa: E402
import tlcaser  # noqa: E402
import tldoc  # noqa: E402
import tlguard  # noqa: E402
import tlterm  # noqa: E402

VERSION = "1.0.0"

SKIP = object()


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #

def default_case() -> Optional[str]:
    for cand in ("/input/case.json", os.path.join(os.getcwd(), "case.json"),
                 os.path.join("/app", "case.json")):
        if os.path.isfile(cand):
            return cand
    return None


def default_work() -> str:
    if os.path.isdir("/app"):
        return "/app/work/tl"
    return os.path.join(os.getcwd(), "work", "tl")


def default_out() -> str:
    if os.path.isdir("/app"):
        return "/app/output"
    return os.path.join(os.getcwd(), "output")


# --------------------------------------------------------------------------- #
# prepare
# --------------------------------------------------------------------------- #

def cmd_prepare(args: argparse.Namespace) -> int:
    started = time.time()
    case_path = args.case or default_case()
    work = args.work or default_work()
    out = args.out or default_out()
    os.makedirs(work, exist_ok=True)
    os.makedirs(os.path.join(work, "batches"), exist_ok=True)
    os.makedirs(os.path.join(work, "out"), exist_ok=True)
    os.makedirs(out, exist_ok=True)

    facts = tlcaser.read_facts(case_path)
    warnings: List[str] = list(facts.warnings)

    # pre-extracted text can stand in for a PDF when no local parser exists
    if args.text:
        txt = tldoc._read_text(args.text)
        if txt is None:
            warnings.append(f"--text file unreadable: {args.text}")
        else:
            facts.materials = [tlcaser.Material(kind="text", label=os.path.basename(args.text),
                                                text=txt, source_key="--text",
                                                sha256=tlcaser.sha256_file(args.text))]
            facts.material_log.append({"key": "--text", "value": args.text, "result": "used"})

    if not facts.materials:
        return _write_failure(facts, work, out, warnings, "no material could be read")

    all_blocks: List[tldoc.Block] = []
    doc_meta: List[Dict[str, Any]] = []
    material_status = "ok"
    samples: List[str] = []

    for index, material in enumerate(facts.materials, start=1):
        doc = tldoc.read_material(material, doc_index=index, max_pages=args.max_pages)
        doc_meta.append({"label": material.label, "kind": material.kind, "status": doc.status,
                         "meta": doc.meta, "warnings": doc.warnings,
                         "sha256": material.sha256, "bytes": material.bytes,
                         "path": material.path})
        warnings.extend(f"{material.label}: {w}" for w in doc.warnings)
        if doc.status in {"failed", "textless", "encrypted"}:
            material_status = doc.status if material_status == "ok" else "partial"
        if doc.status == "partial" and material_status == "ok":
            material_status = "partial"
        blocks = tldoc.merge_continuations(doc.blocks)
        blocks = tldoc.finalize_order(blocks, doc_index=index)
        all_blocks.extend(blocks)
        samples.append(" ".join(b.text for b in blocks[:12]))

    if not all_blocks:
        return _write_failure(facts, work, out, warnings, "material yielded no text block")

    # language decision needs real text, so it is taken after extraction
    facts.languages = tlcaser.infer_languages(facts.case, " ".join(samples))

    selected, scope_log, scope_excluded = _apply_scope(all_blocks, facts.scope)
    if not selected:
        warnings.append("the requested scope matched no block; translating the full material instead")
        selected = [b for b in all_blocks if b.role == "translate"]
        scope_excluded = []
        scope_log["fallback"] = "requested scope matched nothing; full material used"
    for block in scope_excluded:
        block.role = "skip"
        block.skip_reason = "outside the requested scope (%s)" % facts.scope.source
    if args.limit_blocks and len(selected) > args.limit_blocks:
        warnings.append(f"limited to the first {args.limit_blocks} in-scope blocks by --limit-blocks")
        for block in selected[args.limit_blocks:]:
            block.role = "skip"
            block.skip_reason = "beyond --limit-blocks"
        selected = selected[:args.limit_blocks]

    # protect spans before the model ever sees the text
    for block in selected:
        protected, tokens, order = tlguard.protect(block.text)
        block.protected = protected
        block.tokens = tokens

    title = ""
    authors: List[str] = []
    for meta in doc_meta:
        md = (meta.get("meta") or {}).get("metadata") or {}
        title = title or str(md.get("title") or "")
        authors = authors or [str(a) for a in (md.get("authors") or [])]

    candidates = tlterm.extract_candidates(selected, title=title, authors=authors, limit=args.glossary_size)

    prioritized = args.prio == "on" or (args.prio == "auto" and _estimate_batches(selected, args.batch_chars) > 18)
    tldoc.assign_queue(selected, prioritized=prioritized)
    batches = _make_batches([b.to_dict() for b in selected], args.batch_chars, args.batch_items,
                            work, facts.languages)

    manifest = {
        "version": VERSION,
        "case_id": facts.case_id,
        "case_id_source": facts.case_id_source,
        "status": material_status,
        "case_path": case_path,
        "sources": doc_meta,
        "source": _primary_source(doc_meta) or {},
        "languages": facts.languages,
        "scope": {**facts.scope.to_dict(), **scope_log},
        "counts": {
            "blocks_total": len(all_blocks),
            "blocks_translate": sum(1 for b in all_blocks if b.role == "translate"),
            "blocks_selected": len(selected),
            "blocks_skipped": sum(1 for b in all_blocks if b.role != "translate"),
            "chars_protected": sum(len(b.protected) for b in selected),
            "batches": len(batches),
            "glossary_candidates": len(candidates),
        },
        "batches": {"total": len(batches), "files": [b["id"] for b in batches],
                    "items": {b["id"]: b["items"] for b in batches},
                    "char_budget": args.batch_chars, "batch_items": args.batch_items,
                    "prioritised": prioritized},
        "warnings": warnings,
        "assumptions": [
            "bibliography entries, running headers/footers, rotated figure text and author front matter are excluded from translation by design",
            "one source block maps to exactly one bilingual record; a paragraph continuing across a page/column boundary is merged and both locators are kept",
        ],
        "notes": [f"source language={facts.languages.get('source_language')} target={facts.languages.get('target_language')} "
                  f"({facts.languages.get('decided_by')})"],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    _write_json(os.path.join(work, "blocks.json"), [b.to_dict() for b in all_blocks])
    _write_json(os.path.join(work, "manifest.json"), manifest)
    _write_json(os.path.join(work, "glossary_seed.json"), candidates)
    _write_glossary_prompt(work, candidates, facts.languages)

    bundle = tlbuild.assemble(work, facts.case, out, final=False)
    written = tlbuild.write_artifacts(bundle, out, work)

    elapsed = time.time() - started
    print("PREPARE ok in %.1fs" % elapsed)
    print("  case_id        : %s" % facts.case_id)
    print("  material       : %s" % ", ".join(m["label"] for m in doc_meta))
    print("  material status: %s" % material_status)
    print("  languages      : %s -> %s (%s)" % (facts.languages.get("source_language"),
                                                facts.languages.get("target_language"),
                                                facts.languages.get("decided_by")))
    print("  blocks         : %d total, %d to translate, %d selected, %d excluded"
          % (len(all_blocks), manifest["counts"]["blocks_translate"], len(selected),
             manifest["counts"]["blocks_skipped"]))
    print("  batches        : %d  (budget %d chars/batch, %s order)"
          % (len(batches), args.batch_chars, "priority" if prioritized else "reading"))
    print("  glossary seeds : %d  -> fill %s"
          % (len(candidates), os.path.join(work, "glossary.json")))
    print("  first result   : %s (status=%s)" % (os.path.join(out, "result.json"), bundle["status"]))
    if warnings:
        print("  warnings:")
        for warning in warnings[:8]:
            print("    - " + warning)
    print("  files          : %s" % ", ".join(written))
    print("NEXT: 1) write %s  2) translate batches  3) run checkpoint 4) run final"
          % os.path.join(work, "glossary.json"))
    return 0


def _primary_source(doc_meta: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for item in doc_meta:
        meta = item.get("meta") or {}
        if meta.get("file"):
            md = meta.get("metadata") or {}
            return {
                "file": meta.get("file"), "pages": meta.get("pages"),
                "backend": meta.get("backend"), "backend_version": meta.get("backend_version"),
                "sha256": item.get("sha256"), "bytes": item.get("bytes"),
                "characters": meta.get("characters"),
                "title": md.get("title") or "", "authors": md.get("authors") or [],
                "n_references": meta.get("n_references"), "textless_pages": meta.get("textless_pages") or [],
                "path": item.get("path"),
            }
    return None


def _write_failure(facts: tlcaser.CaseFacts, work: str, out: str,
                   warnings: List[str], reason: str) -> int:
    """Still leave a contract-shaped, honest result behind."""
    os.makedirs(work, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    manifest = {
        "version": VERSION, "case_id": facts.case_id, "case_id_source": facts.case_id_source,
        "status": "failed", "sources": [], "source": {}, "languages": facts.languages,
        "scope": facts.scope.to_dict(), "counts": {"blocks_total": 0, "blocks_translate": 0,
                                                   "blocks_selected": 0, "blocks_skipped": 0,
                                                   "chars_protected": 0, "batches": 0,
                                                   "glossary_candidates": 0},
        "batches": {"total": 0, "files": []},
        "warnings": list(warnings) + [reason], "assumptions": [], "notes": [],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _write_json(os.path.join(work, "blocks.json"), [])
    _write_json(os.path.join(work, "manifest.json"), manifest)
    bundle = tlbuild.assemble(work, facts.case, out, final=True)
    tlbuild.write_artifacts(bundle, out, work)
    print("PREPARE failed: %s" % reason)
    for warning in warnings[:10]:
        print("  - " + warning)
    print("  an honest result.json was written with status=failed and the reason above")
    return 2


def _apply_scope(blocks: List[tldoc.Block],
                 scope: tlcaser.Scope) -> "tuple[List[tldoc.Block], Dict[str, Any], List[tldoc.Block]]":
    """Split translatable blocks into in-scope and out-of-scope (no mutation here)."""
    log: Dict[str, Any] = {"pages": scope.pages, "sections": scope.sections,
                           "decided_from": scope.source, "excluded_blocks": 0}
    translate = [b for b in blocks if b.role == "translate"]
    if not scope.pages and not scope.sections:
        return translate, log, []
    chosen: List[tldoc.Block] = []
    excluded: List[tldoc.Block] = []
    for block in translate:
        if scope.pages:
            first, last = scope.pages
            if not (first <= block.page <= last or first <= block.page_end <= last):
                excluded.append(block)
                continue
        if scope.sections:
            number = (block.section_number or "").strip()
            if not any(number == sec or number.startswith(sec + ".") for sec in scope.sections):
                excluded.append(block)
                continue
        chosen.append(block)
    log["excluded_blocks"] = len(excluded)
    return chosen, log, excluded


def _estimate_batches(blocks: List[tldoc.Block], budget: int) -> int:
    total = sum(len(b.protected) or len(b.text) for b in blocks)
    return max(1, int(total / max(400, budget)) + 1)


def _make_batches(records: List[Dict[str, Any]], char_budget: int, max_items: int,
                  work: str, languages: Dict[str, str],
                  grouping: Optional[Dict[str, List[str]]] = None) -> List[Dict[str, Any]]:
    """Group blocks into batch files; `grouping` replays an existing plan verbatim."""
    if grouping:
        by_bid = {rec.get("bid"): rec for rec in records}
        groups: List[List[Dict[str, Any]]] = [
            [by_bid[bid] for bid in bids if bid in by_bid]
            for _name, bids in sorted(grouping.items())
        ]
        groups = [g for g in groups if g]
    else:
        ordered = sorted(records, key=lambda r: r.get("queue", r.get("order", 0)))
        groups = []
        current: List[Dict[str, Any]] = []
        chars = 0
        for record in ordered:
            size = len(record.get("protected") or record.get("text") or "")
            if current and (chars + size > char_budget or len(current) >= max_items):
                groups.append(current)
                current, chars = [], 0
            current.append(record)
            chars += size
        if current:
            groups.append(current)

    terms, _issues = tlterm.load_glossary(os.path.join(work, "glossary.json"))
    batches: List[Dict[str, Any]] = []
    for number, group in enumerate(groups, start=1):
        batch_id = f"B{number:03d}"
        path = os.path.join(work, "batches", batch_id + ".md")
        body = _render_batch(batch_id, group, languages, work, terms)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)
        batches.append({"id": batch_id, "items": [r.get("bid") for r in group],
                        "chars": sum(len(r.get("protected") or "") for r in group),
                        "file": path})
    return batches


def _refresh_batches(work: str, manifest: Dict[str, Any]) -> None:
    """Re-render batch files so they carry the glossary slice committed after `prepare`."""
    records = tlbuild.read_json(os.path.join(work, "blocks.json"), []) or []
    languages = manifest.get("languages") or {}
    grouping = ((manifest.get("batches") or {}).get("items") or {})
    if not records or not grouping:
        return
    batches = _make_batches(records, int((manifest.get("batches") or {}).get("char_budget") or 3200),
                            int((manifest.get("batches") or {}).get("batch_items") or 14),
                            work, languages, grouping=grouping)
    manifest["batches"]["char_budget"] = (manifest.get("batches") or {}).get("char_budget") or 3200
    manifest["batches"]["items"] = {b["id"]: b["items"] for b in batches}
    manifest["batches"]["total"] = len(batches)


def _render_batch(batch_id: str, group: List[Dict[str, Any]], languages: Dict[str, str],
                  work: str, terms: Optional[List[Dict[str, Any]]] = None) -> str:
    if terms is None:
        terms, _issues = tlterm.load_glossary(os.path.join(work, "glossary.json"))
    out_path = os.path.join(work, "out", batch_id + ".json")
    total_chars = sum(len(r.get("protected") or "") for r in group)
    lines = [
        f"# Batch {batch_id} · {len(group)} block(s) · {total_chars} protected chars",
        "",
        f"Target language: {languages.get('target_language_name', 'Simplified Chinese (zh-CN)')}.",
        f"Write the JSON to: {out_path}",
        "",
        "Output shape (one object, every item, no commentary around it):",
        '{"batch":"%s","items":[{"bid":"<id>","target":"<translation>","note":"<optional>"}]}' % batch_id,
        "",
        "Hard rules:",
        "1. Translate every block fully; do not summarise, merge, split or skip.",
        "2. Keep every `[[T#]]` placeholder exactly as written, in the same order.",
        "3. Use the glossary slice below exactly; it was committed before translating.",
        "4. Keep section numbers, table `|` rows, equation symbols and line breaks of tables.",
        "5. If a phrase cannot be rendered faithfully, translate what you can and put the reason in `note`.",
        "",
    ]
    glossary_slice = tlterm.terms_for_text("\n".join(str(r.get("text") or "") for r in group), terms)
    if glossary_slice:
        lines.append("## Glossary slice (must be used exactly)")
        lines.append("")
        for term in glossary_slice:
            form = term["source"] if term.get("keep_english") else term["target"]
            lines.append(f"- `{term['source']}` -> `{form}`")
        lines.append("")
    else:
        lines.append("## Glossary slice")
        lines.append("")
        lines.append("(no committed term occurs in this batch)")
        lines.append("")

    token_lines: List[str] = []
    for record in group:
        pairs = record.get("tokens") or {}
        if pairs:
            joined = ", ".join(f"{token}=`{original}`" for token, original in pairs.items())
            token_lines.append(f"- `{record.get('bid')}`: {joined}")
    if token_lines:
        lines.append("## Protected spans in this batch (keep each placeholder, translate around it)")
        lines.append("")
        lines.extend(token_lines[:80])
        lines.append("")

    for record in group:
        kind = record.get("kind", "paragraph")
        head = f"## {record.get('bid')} · {kind}"
        number = str(record.get("section_number") or "").strip()
        if record.get("section"):
            head += f" · §{number + ' ' if number else ''}{record.get('section')}"
        if kind == "table":
            head += " · markdown table, keep rows and pipes"
        if kind == "heading":
            head += " · keep the section number"
        lines.append(head)
        lines.append("")
        lines.append(str(record.get("protected") or record.get("text") or ""))
        lines.append("")
    return "\n".join(lines)


def _write_glossary_prompt(work: str, candidates: List[Dict[str, Any]],
                           languages: Dict[str, str]) -> None:
    template = {
        "target_language": languages.get("target_language_name", ""),
        "terms": [
            {"source": item["source"], "target": "", "keep_english": False,
             "basis": "", "count": item["count"]}
            for item in candidates
        ],
    }
    _write_json(os.path.join(work, "glossary.template.json"), template)
    lines = [
        "# Glossary candidates",
        "",
        f"Target language: {languages.get('target_language_name', '')}",
        "",
        "Decide the wording of the domain terms **once**, before translating anything.",
        "Fill `target` (or set `keep_english: true` for terms that stay in English) and write",
        "`glossary.json` next to this file, using the structure of `glossary.template.json`.",
        "",
        "- pick 15-40 entries that are real domain terms in this material (skip generic words",
        "  such as *model*, *input*, *output* unless the paper uses them as terms of art);",
        "- if the same concept has several spellings, put the canonical one in `source` and the",
        "  others in `aliases`;",
        "- `basis` is one short phrase on why this rendering was chosen;",
        "- every entry must appear in the material: entries that cannot be found are dropped.",
        "",
        "| # | term | count | in title | in headings | looks like | context |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, item in enumerate(candidates, start=1):
        context = (item.get("context") or "").replace("|", "\\|")
        lines.append("| %d | `%s` | %d | %s | %d | %s | %s |" % (
            i, item["source"], item["count"], "yes" if item["in_title"] else "",
            item["in_headings"], item.get("acronym_of") or "", context[:120]))
    with open(os.path.join(work, "GLOSSARY.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------- #
# status / checkpoint / final
# --------------------------------------------------------------------------- #

def cmd_status(args: argparse.Namespace) -> int:
    work = args.work or default_work()
    manifest = tlbuild.read_json(os.path.join(work, "manifest.json"), {}) or {}
    info = tlbuild.batch_status(work)
    glossary, issues = tlterm.load_glossary(os.path.join(work, "glossary.json"))
    print("STATUS")
    print("  case_id   : %s" % manifest.get("case_id", "?"))
    print("  batches   : %d/%d done, missing: %s" % (
        info["counts"]["done"], info["counts"]["total"],
        ", ".join(info["missing"][:8]) or "none"))
    print("  glossary  : %d term(s)%s" % (len(glossary), "" if glossary else "  <-- write it first"))
    if issues:
        for issue in issues[:4]:
            print("    ! " + issue)
    return 0


def cmd_checkpoint(args: argparse.Namespace) -> int:
    return _assemble_and_write(args, final=False)


def cmd_final(args: argparse.Namespace) -> int:
    return _assemble_and_write(args, final=True)


def _assemble_and_write(args: argparse.Namespace, final: bool) -> int:
    work = args.work or default_work()
    out = args.out or default_out()
    manifest = tlbuild.read_json(os.path.join(work, "manifest.json"))
    if not manifest:
        print("ERROR: no manifest in %s — run `prepare` first" % work)
        return 2
    case_path = args.case or manifest.get("case_path") or default_case()
    case, warnings = tlcaser.load_case(case_path) if case_path else ({}, ["no case path"])
    if not case:
        case = {"case_id": manifest.get("case_id", "")}
    _refresh_batches(work, manifest)
    bundle = tlbuild.assemble(work, case, out, final=final)
    written = tlbuild.write_artifacts(bundle, out, work)
    verification = bundle["verification"]
    coverage = verification["paragraph_coverage"]
    print("%s  status=%s  blocks=%d/%d  glossary=%d  review=%d"
          % ("FINAL" if final else "CHECKPOINT", bundle["status"],
             coverage["translated"], coverage["in_scope"],
             verification["glossary_consistency"]["terms"], len(bundle["review"])))
    print("  checks: " + ", ".join("%s=%s" % (c["id"], "ok" if c["ok"] else "FAIL")
                                   for c in verification["checks"]))
    if bundle["review"]:
        shown = 0
        for item in bundle["review"]:
            if item.get("severity") != "high":
                continue
            print("  ! %s (%s): %s" % (item["bid"], item["locator"], "; ".join(item["issues"])[:160]))
            shown += 1
            if shown >= 8:
                break
        if not shown:
            print("  (no high-severity item; %d non-blocking finding(s))" % len(bundle["review"]))
    print("  output: %s" % ", ".join(written))
    if final:
        rate = coverage["rate"]
        print("  coverage=%.3f  glossary_rate=%.3f  numbers_missing=%d  citations_missing=%d"
              % (rate, verification["glossary_consistency"]["rate"],
                 verification["marker_preservation"]["numbers_missing"],
                 verification["marker_preservation"]["citations_missing"]))
        if coverage["missing_count"]:
            print("  untranslated: " + ", ".join(coverage["missing"][:10]))
        print("  next: fix the flagged blocks (rewrite their batch file item) and rerun `final`, "
              "or stop here — result.json is already valid.")
    return 0


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #

def cmd_validate(args: argparse.Namespace) -> int:
    out = args.out or default_out()
    result_path = os.path.join(out, "result.json")
    problems: List[str] = []
    try:
        with open(result_path, "r", encoding="utf-8-sig") as fh:
            result = json.load(fh)
    except (OSError, ValueError) as exc:
        print("FAIL: result.json unreadable: %s" % exc)
        return 1
    if not isinstance(result, dict):
        print("FAIL: result.json root is not an object")
        return 1

    meta = result.get("submission_meta") or {}
    manifest = tlbuild.read_json(os.path.join(args.work or default_work(), "manifest.json"), {}) or {}
    expected_case = str(meta.get("case_id") or manifest.get("case_id") or "")
    if not result.get("case_id") and not expected_case:
        problems.append("no case_id anywhere")
    if expected_case and str(result.get("case_id") or "") != expected_case:
        problems.append("result.case_id %r != %r" % (result.get("case_id"), expected_case))
    if str(meta.get("case_id") or "") != expected_case:
        problems.append("submission_meta.case_id missing or different")

    coverage = meta.get("contract_coverage") or {}
    if coverage.get("declared"):
        if coverage.get("missing"):
            problems.append("contract fields not filled: " + ", ".join(coverage["missing"]))
    else:
        problems.append("no output_contract found in the case: field coverage cannot be checked")

    status = str(meta.get("status") or result.get("status") or "")
    if status not in {"complete", "partial", "failed"}:
        problems.append("unknown status %r" % status)
    if status == "complete":
        if meta.get("degradations"):
            problems.append("status=complete but degradations are recorded")
        for check in (meta.get("contract_coverage") or {}).get("missing") or []:
            problems.append("status=complete but contract field empty: " + check)

    records = result.get("bilingual") or []
    if not isinstance(records, list):
        problems.append("bilingual records are not a list")
    else:
        bids = [r.get("bid") for r in records if isinstance(r, dict)]
        if len(bids) != len(set(bids)):
            problems.append("duplicate bid in bilingual records")
        for record in records:
            if not isinstance(record, dict):
                continue
            if not record.get("locator"):
                problems.append("record without locator: %r" % record.get("bid"))
                break
            if record.get("target") and tlguard.TOKEN_RE.search(str(record.get("target"))):
                problems.append("unresolved placeholder left in %r" % record.get("bid"))
                break

    if problems:
        print("VALIDATE FAIL (%d problem(s)):" % len(problems))
        for problem in problems:
            print("  - " + problem)
        return 1
    print("VALIDATE PASS: case_id, contract coverage, status honesty, locators and placeholders all consistent")
    return 0


# --------------------------------------------------------------------------- #
# probe / selftest
# --------------------------------------------------------------------------- #

def cmd_probe(args: argparse.Namespace) -> int:
    print(json.dumps({
        "skill": "pa01-research-paper-translation",
        "version": VERSION,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "cwd": os.getcwd(),
        "pdf_engine": _pdf_engine_probe(),
        "paths": {"case": args.case or default_case(), "work": args.work or default_work(),
                  "out": args.out or default_out(),
                  "/input": os.path.isdir("/input"), "/app": os.path.isdir("/app")},
    }, ensure_ascii=False, indent=2))
    return 0


def _pdf_engine_probe() -> Dict[str, Any]:
    try:
        from pdfkit import backends
        report = backends.probe_backends() if hasattr(backends, "probe_backends") else {}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"available": True, "backends": report}


def cmd_selftest(args: argparse.Namespace) -> int:
    """Run the packaged synthetic example with no model and no network."""
    import tempfile
    example = os.path.join(os.path.dirname(HERE), "examples")
    case_path = os.path.join(example, "synthetic_case.json")
    sandbox = tempfile.mkdtemp(prefix="tl-selftest-")
    work = args.work or os.path.join(sandbox, "work")
    out = args.out or os.path.join(sandbox, "out")
    if not os.path.isfile(case_path):
        print("FAIL: packaged example missing at %s" % case_path)
        return 1
    ns = argparse.Namespace(case=case_path, work=work, out=out, max_pages=None, text=None,
                            batch_chars=3200, batch_items=14, prio="auto", limit_blocks=0,
                            glossary_size=60)
    code = cmd_prepare(ns)
    if code != 0:
        print("SELFTEST FAIL: prepare returned %d" % code)
        return 1

    # a synthetic, hand-written glossary + translations prove the merge/verify path
    example_out = os.path.join(example, "example_batches")
    if os.path.isdir(example_out):
        os.makedirs(os.path.join(work, "out"), exist_ok=True)
        for name in sorted(os.listdir(example_out)):
            if name.endswith(".json"):
                src = os.path.join(example_out, name)
                with open(src, "r", encoding="utf-8-sig") as fh:
                    payload = fh.read()
                with open(os.path.join(work, "out", name), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(payload)
        gloss = os.path.join(example, "example_glossary.json")
        if os.path.isfile(gloss):
            with open(gloss, "r", encoding="utf-8-sig") as fh:
                payload = fh.read()
            with open(os.path.join(work, "glossary.json"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
    fin = argparse.Namespace(work=work, out=out, case=case_path)
    cmd_final(fin)
    bundle = tlbuild.assemble(work, json.load(open(case_path, encoding="utf-8")), out, final=True)
    problems = []
    if not bundle["bilingual"]:
        problems.append("no bilingual records")
    if bundle["verification"]["paragraph_coverage"]["translated"] == 0:
        problems.append("nothing translated by the example batches")
    for record in bundle["bilingual"]:
        if not record.get("locator"):
            problems.append("record without locator")
            break
    if problems:
        print("SELFTEST FAIL: " + "; ".join(problems))
        return 1
    print("SELFTEST PASS: example material -> %d bilingual record(s), status=%s"
          % (len(bundle["bilingual"]), bundle["status"]))
    return 0


# --------------------------------------------------------------------------- #
# wiring
# --------------------------------------------------------------------------- #

def _write_json(path: str, payload: Any) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tl.py", description="pa01 research-paper translation skill")
    sub = parser.add_subparsers(dest="command")

    def common(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--case", default=None, help="path to case.json (default: /input/case.json)")
        p.add_argument("--work", default=None, help="working directory (default: /app/work/tl)")
        p.add_argument("--out", default=None, help="output directory (default: /app/output)")
        return p

    common(sub.add_parser("probe", help="show the runtime this skill sees"))
    prep = common(sub.add_parser("prepare", help="read the material and build batches"))
    prep.add_argument("--max-pages", type=int, default=0, help="only read the first N pages")
    prep.add_argument("--text", default=None, help="use this pre-extracted text file instead of parsing a PDF")
    prep.add_argument("--batch-chars", type=int, default=3200, help="protected characters per batch")
    prep.add_argument("--batch-items", type=int, default=14, help="blocks per batch at most")
    prep.add_argument("--prio", choices=["auto", "on", "off"], default="auto",
                      help="order batches by structural importance when the material is long")
    prep.add_argument("--limit-blocks", type=int, default=0, help="translate at most N blocks")
    prep.add_argument("--glossary-size", type=int, default=60, help="glossary candidates to propose")
    common(sub.add_parser("status", help="batch progress"))
    common(sub.add_parser("checkpoint", help="merge what exists into result.json"))
    common(sub.add_parser("final", help="final assembly and self-check"))
    common(sub.add_parser("validate", help="strict check of result.json"))
    common(sub.add_parser("selftest", help="run the packaged synthetic example"))
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "probe"
    if command == "prepare":
        return cmd_prepare(args)
    if command == "status":
        return cmd_status(args)
    if command == "checkpoint":
        return cmd_checkpoint(args)
    if command == "final":
        return cmd_final(args)
    if command == "validate":
        return cmd_validate(args)
    if command == "selftest":
        return cmd_selftest(args)
    return cmd_probe(args)


if __name__ == "__main__":
    sys.exit(main())
