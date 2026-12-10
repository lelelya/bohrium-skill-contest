# -*- coding: utf-8 -*-
"""tlbuild — merge batch outputs into the canonical payload and the result files.

`prepare` calls this once with zero translations so a contract-valid result.json
exists from the first minute; `checkpoint` and `final` call it again with whatever
the model has produced so far. Honest status is computed here and nowhere else.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import tlcontract
import tlguard
import tlterm

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


# --------------------------------------------------------------------------- #
# tolerant batch output reading
# --------------------------------------------------------------------------- #

def _repair_json(text: str) -> str:
    """Escape raw control characters inside strings, drop trailing commas."""
    out: List[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if ch == "\\":
                out.append(ch)
                escaped = True
                continue
            if ch == '"':
                out.append(ch)
                in_string = False
                continue
            if ch == "\n":
                out.append("\\n")
                continue
            if ch == "\r":
                continue
            if ch == "\t":
                out.append("\\t")
                continue
            out.append(ch)
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            continue
        out.append(ch)
    repaired = "".join(out)
    repaired = re.sub(r",(\s*[}\]])", r"\1", repaired)
    return repaired


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    fence = re.match(r"^```[a-zA-Z0-9_-]*\s*\n(.*)\n```\s*$", stripped, re.S)
    if fence:
        return fence.group(1).strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", stripped)
        stripped = re.sub(r"\s*```\s*$", "", stripped)
    return stripped.strip()


def _sample_pairs(text: str) -> List[Dict[str, str]]:
    """Last resort: scrape `bid` / `target` pairs out of a broken file."""
    pairs: List[Dict[str, str]] = []
    pattern = re.compile(r'"bid"\s*:\s*"([^"]+)"\s*,\s*"target"\s*:\s*"', re.S)
    for match in pattern.finditer(text):
        bid = match.group(1)
        start = match.end()
        i, escaped, buf = start, False, []
        while i < len(text):
            ch = text[i]
            if escaped:
                buf.append(ch)
                escaped = False
            elif ch == "\\":
                buf.append(ch)
                escaped = True
            elif ch == '"':
                break
            else:
                buf.append(ch)
            i += 1
        raw = "".join(buf)
        try:
            target = json.loads('"' + raw + '"')
        except ValueError:
            target = raw.replace("\\n", "\n")
        pairs.append({"bid": bid, "target": target})
    return pairs


def parse_batch_file(path: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Read one model-written batch file; never raise on a malformed file."""
    issues: List[str] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = fh.read()
    except OSError as exc:
        return [], [f"{os.path.basename(path)}: unreadable ({exc})"]
    text = _strip_fence(raw)
    if not text:
        return [], [f"{os.path.basename(path)}: empty"]
    data: Any = None
    for attempt in (text, _repair_json(text)):
        try:
            data = json.loads(attempt)
            break
        except ValueError:
            continue
    items: List[Dict[str, Any]] = []
    if isinstance(data, dict):
        container = data.get("items") or data.get("translations") or data.get("paragraphs") or data.get("blocks")
        if isinstance(container, list):
            items = [x for x in container if isinstance(x, dict)]
        elif isinstance(container, dict):
            items = [{"bid": k, **(v if isinstance(v, dict) else {"target": v})} for k, v in container.items()]
        elif "bid" in data:
            items = [data]
        else:
            issues.append(f"{os.path.basename(path)}: object without an items array")
    elif isinstance(data, list):
        items = [x for x in data if isinstance(x, dict)]
    if not items:
        scraped = _sample_pairs(text)
        if scraped:
            items = scraped
            issues.append(f"{os.path.basename(path)}: JSON repair failed, recovered {len(scraped)} pair(s) by scanning")
        else:
            issues.append(f"{os.path.basename(path)}: could not be parsed as JSON at all")
            return [], issues
    out = []
    for item in items:
        bid = str(item.get("bid") or item.get("id") or item.get("locator") or "").strip()
        target = item.get("target")
        if target is None:
            target = item.get("translation") or item.get("text") or item.get("zh") or ""
        if not bid:
            continue
        out.append({"bid": bid, "target": str(target), "note": str(item.get("note") or ""),
                    "basis": str(item.get("basis") or "")})
    return out, issues


def load_outputs(work: str) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    out_dir = os.path.join(work, "out")
    merged: Dict[str, Dict[str, Any]] = {}
    issues: List[str] = []
    if not os.path.isdir(out_dir):
        return merged, issues
    for name in sorted(os.listdir(out_dir)):
        if not name.endswith(".json"):
            continue
        items, problems = parse_batch_file(os.path.join(out_dir, name))
        issues.extend(problems)
        for item in items:
            if item["bid"] in merged:
                issues.append(f"duplicate bid across batch files, later one kept: {item['bid']}")
            item["source_file"] = name
            merged[item["bid"]] = item
    return merged, issues


def batch_status(work: str) -> Dict[str, Any]:
    batch_dir = os.path.join(work, "batches")
    out_dir = os.path.join(work, "out")
    batches = sorted(n[:-3] for n in os.listdir(batch_dir)) if os.path.isdir(batch_dir) else []
    done = set()
    if os.path.isdir(out_dir):
        done = {os.path.splitext(n)[0] for n in os.listdir(out_dir) if n.endswith(".json")}
    info = {"batches": batches, "done": sorted(done & set(batches)),
            "missing": [b for b in batches if b not in done]}
    info["counts"] = {"total": len(batches), "done": len(info["done"]), "missing": len(info["missing"])}
    return info


# --------------------------------------------------------------------------- #
# reading the prepared work directory
# --------------------------------------------------------------------------- #

def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def load_work(work: str) -> Dict[str, Any]:
    blocks = read_json(os.path.join(work, "blocks.json"), []) or []
    manifest = read_json(os.path.join(work, "manifest.json"), {}) or {}
    glossary, g_issues = tlterm.load_glossary(os.path.join(work, "glossary.json"))
    outputs, o_issues = load_outputs(work)
    return {"blocks": blocks, "manifest": manifest, "glossary": glossary,
            "glossary_issues": g_issues, "outputs": outputs, "output_issues": o_issues}


# --------------------------------------------------------------------------- #
# assembly
# --------------------------------------------------------------------------- #

def assemble(work: str, case: Dict[str, Any], out_dir: str,
             final: bool = False) -> Dict[str, Any]:
    data = load_work(work)
    blocks: List[Dict[str, Any]] = data["blocks"]
    manifest: Dict[str, Any] = data["manifest"]
    glossary: List[Dict[str, Any]] = data["glossary"]
    outputs: Dict[str, Dict[str, Any]] = data["outputs"]

    translate_blocks = [b for b in blocks if b.get("role") == "translate"]
    skipped = [b for b in blocks if b.get("role") != "translate"]

    source_text = "\n".join(b.get("text", "") for b in translate_blocks)
    glossary, g_extra = tlterm.validate_glossary(glossary, source_text)
    glossary_issues = list(data.get("glossary_issues") or []) + g_extra

    bilingual: List[Dict[str, Any]] = []
    review: List[Dict[str, Any]] = []
    block_terms: List[Dict[str, Any]] = []
    marker_issues: List[Dict[str, Any]] = []
    token_missing_total = 0
    typed_directly_total = 0
    unknown_tokens_total = 0
    numbers_missing_total = 0
    numbers_added_total = 0
    citations_missing_total = 0
    numbers_missing_list: List[str] = []
    numbers_added_list: List[str] = []
    citations_missing_list: List[str] = []
    untranslated: List[str] = []
    empty_targets: List[str] = []

    for block in blocks:
        if block.get("role") != "translate":
            continue
        bid = block.get("bid", "")
        item = outputs.get(bid)
        target_raw = (item or {}).get("target", "")
        note = (item or {}).get("note", "")
        tokens = block.get("tokens") or {}
        findings: Dict[str, Any] = {}
        target = ""
        block_review: List[str] = []

        if not target_raw.strip():
            untranslated.append(bid)
        else:
            restored = tlguard.restore(target_raw, tokens)
            target = restored["text"]
            if restored["missing"]:
                token_missing_total += len(restored["missing"])
                block_review.append("placeholders missing: " + ", ".join(restored["missing"][:6]))
            if restored["typed_directly"]:
                typed_directly_total += len(restored["typed_directly"])
            if restored["unknown_tokens"]:
                unknown_tokens_total += len(restored["unknown_tokens"])
                block_review.append("unknown placeholders written: " + ", ".join(restored["unknown_tokens"][:4]))
            if restored["leftover_tokens"]:
                block_review.append("unresolved placeholder tokens remain")
            if not target.strip():
                empty_targets.append(bid)
            findings = tlguard.audit(block.get("text", ""), target, tokens)
            if findings["numbers_missing"]:
                numbers_missing_total += len(findings["numbers_missing"])
                numbers_missing_list.extend(findings["numbers_missing"])
                block_review.append("numbers missing: " + ", ".join(findings["numbers_missing"][:6]))
            if findings["numbers_added"]:
                numbers_added_total += len(findings["numbers_added"])
                numbers_added_list.extend(findings["numbers_added"])
                block_review.append("numbers not in source: " + ", ".join(findings["numbers_added"][:6]))
            if findings["citations_missing"]:
                citations_missing_total += len(findings["citations_missing"])
                citations_missing_list.extend(findings["citations_missing"])
                block_review.append("citation markers missing: " + ", ".join(findings["citations_missing"][:4]))
            if not findings["table_shape_ok"]:
                block_review.append("table row/pipe structure changed")

        term_findings = tlterm.check_block(block.get("text", ""), target, glossary) if target else []
        record_terms = []
        for tf in term_findings:
            record_terms.append(tf["term"])
            if not tf["ok"]:
                block_review.append(f"glossary: {tf['term']} should be {tf['required']!r}")
        block_terms.append({"bid": bid, "findings": term_findings})
        if block_review:
            severity = "high" if any(k in " ".join(block_review) for k in
                                     ("placeholders missing", "numbers missing", "citation markers missing",
                                      "unknown placeholders", "table row")) else "medium"
            review.append({"bid": bid, "locator": block.get("locator", ""),
                           "severity": severity, "issues": block_review,
                           "section": block.get("section", ""),
                           "source_excerpt": block.get("text", "")[:160]})
            marker_issues.append({"bid": bid, "issues": block_review})

        record = {
            "bid": bid,
            "doc": block.get("doc", 1),
            "locator": block.get("locator", ""),
            "page": block.get("page", 1),
            "page_end": block.get("page_end", block.get("page", 1)),
            "order": block.get("order", 0),
            "kind": block.get("kind", "paragraph"),
            "section": block.get("section", ""),
            "source": block.get("text", ""),
            "target": target,
            "glossary_terms": record_terms,
            "translated": bool(target.strip()),
            "needs_review": bool(block_review),
        }
        if block.get("merged_from"):
            record["merged_from"] = block["merged_from"]
        if note:
            record["note"] = note
        if block_review:
            record["review"] = block_review
        bilingual.append(record)

    for bid in untranslated:
        block = next((b for b in blocks if b.get("bid") == bid), {})
        review.append({"bid": bid, "locator": block.get("locator", ""), "severity": "high",
                       "issues": ["not translated yet"], "section": block.get("section", ""),
                       "source_excerpt": block.get("text", "")[:160]})

    consistency = tlterm.summarize_consistency(block_terms)

    coverage_total = len(translate_blocks)
    coverage_done = coverage_total - len(untranslated)
    excluded = _excluded_summary(skipped, blocks)

    checks = _build_checks(
        coverage_total=coverage_total, coverage_done=coverage_done,
        consistent=consistency, token_missing=token_missing_total,
        numbers_missing=numbers_missing_total, citations_missing=citations_missing_total,
        unknown_tokens=unknown_tokens_total,
    )

    degradations = _degradations(
        manifest=manifest, untranslated=len(untranslated), glossary=glossary,
        glossary_issues=glossary_issues, consistency=consistency,
        numbers_missing=numbers_missing_total, citations_missing=citations_missing_total,
        token_missing=token_missing_total, output_issues=data.get("output_issues") or [],
    )
    totals = {
        "blocks_total": len(blocks),
        "blocks_translatable": coverage_total,
        "blocks_translated": coverage_done,
        "chars_source": sum(len(b.get("text", "")) for b in translate_blocks),
        "chars_target": sum(len(b.get("target", "") or "") for b in bilingual),
        "glossary_terms": len(glossary),
        "review_items": len(review),
    }

    verification = {
        "paragraph_coverage": {
            "in_scope": coverage_total, "translated": coverage_done,
            "missing": untranslated[:200], "missing_count": len(untranslated),
            "rate": round(coverage_done / coverage_total, 4) if coverage_total else 0.0,
        },
        "alignment": {
            "records": len(bilingual),
            "unique_bids": len({r["bid"] for r in bilingual}),
            "duplicate_bids": [k for k, v in Counter(r["bid"] for r in bilingual).items() if v > 1],
            "missing_locators": [r["bid"] for r in bilingual if not r.get("locator")],
            "merged_continuations": sum(1 for r in bilingual if r.get("merged_from")),
        },
        "glossary_consistency": {
            "terms": len(glossary), "applicable": consistency["applicable"],
            "satisfied": consistency["satisfied"], "rate": consistency["rate"],
            "violations": consistency["violations"][:200],
            "violation_count": len(consistency["violations"]),
        },
        "marker_preservation": {
            "numbers_missing": numbers_missing_total,
            "numbers_added": numbers_added_total,
            "citations_missing": citations_missing_total,
            "numbers_missing_list": numbers_missing_list[:50],
            "numbers_added_list": numbers_added_list[:50],
            "citations_missing_list": citations_missing_list[:50],
            "blocks_with_findings": len(marker_issues),
            "details": marker_issues[:200],
        },
        "placeholder_restore": {
            "tokens_in_scope": sum(len(b.get("tokens") or {}) for b in translate_blocks),
            "missing": token_missing_total,
            "typed_directly": typed_directly_total,
            "unknown": unknown_tokens_total,
        },
        "checks": checks,
        "needs_review": review,
        "totals": totals,
        "review_counts": dict(Counter(item["severity"] for item in review)),
    }

    canonical = {
        "case_id": manifest.get("case_id", ""),
        "status": "partial",
        "source": manifest.get("source") or {},
        "scope": {
            "target_language": manifest.get("languages", {}).get("target_language", ""),
            "source_language": manifest.get("languages", {}).get("source_language", ""),
            "target_language_name": manifest.get("languages", {}).get("target_language_name", ""),
            "language_decision": manifest.get("languages", {}).get("decided_by", ""),
            "case_scope": manifest.get("scope") or {},
            "translated_blocks": coverage_done,
            "translatable_blocks": coverage_total,
            "excluded": excluded,
        },
        "bilingual": bilingual,
        "paragraphs": bilingual,
        "translations": bilingual,
        "translation": "\n\n".join(r["target"] for r in bilingual if r["target"].strip()),
        "glossary": glossary,
        "terms": glossary,
        "term_count": len(glossary),
        "verification": verification,
        "checks": verification,
        "summary": totals,
        "method": _method_payload(manifest),
        "needs_review": review,
        "excluded": excluded,
        "evidence": [{"bid": r["bid"], "locator": r["locator"], "section": r["section"],
                      "source_excerpt": r["source"][:200]} for r in bilingual],
        "locators": [r["locator"] for r in bilingual],
        "target_language": manifest.get("languages", {}).get("target_language_name", ""),
        "source_language": manifest.get("languages", {}).get("source_language", ""),
        "notes": manifest.get("notes") or [],
    }

    # A contract field this skill cannot fill is reported, never guessed. Only a
    # required field makes the run partial, and the reason stays machine readable.
    probe = tlcontract.map_contract(case, canonical)
    unfilled = [r for r in probe["report"] if not r["filled"]]
    for item in unfilled:
        if item.get("required", True):
            degradations.append({"field": item["field"],
                                 "reason": "no canonical payload matched this contract field"})

    status = _decide_status(
        translate_blocks=translate_blocks, untranslated=untranslated,
        review=review, degradations=degradations, glossary=glossary,
        token_missing=token_missing_total, numbers_missing=numbers_missing_total,
        citations_missing=citations_missing_total, unknown_tokens=unknown_tokens_total,
        manifest=manifest,
    )
    canonical["status"] = status

    meta = {
        "case_id": manifest.get("case_id", ""),
        "case_id_source": manifest.get("case_id_source", ""),
        "status": status,
        "sources": manifest.get("sources") or [],
        "degradations": degradations,
        "run": {
            "skill": "pa01-research-paper-translation",
            "version": manifest.get("version", "1.0.0"),
            "stage": "final" if final else "checkpoint",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "backend": manifest.get("backend", ""),
            "batches": manifest.get("batches", {}),
            "target_language": manifest.get("languages", {}).get("target_language", ""),
        },
        "contract_mapping": [],
        "contract_shape": "",
        "contract_fields": [],
        "contract_warnings": [],
        "assumptions": manifest.get("assumptions") or [],
        "warnings": (manifest.get("warnings") or []) + glossary_issues + (data.get("output_issues") or []),
        "status_reason": _status_reason(status, untranslated, review, degradations),
    }

    result = tlcontract.build_contract_result(case, canonical, meta)
    # keep the canonical records reachable even when the contract did not name them,
    # but never duplicate a payload the contract already carries
    mapped = {str(item.get("mapped_to") or "") for item in
              (result.get("submission_meta") or {}).get("contract_mapping", [])
              if item.get("filled")}
    for group in ({"bilingual", "paragraphs", "translations"}, {"glossary", "terms"},
                  {"verification", "checks"}):
        if group & mapped:
            mapped |= group
    for key in ("bilingual", "glossary", "verification", "scope", "source", "method", "summary"):
        if key not in result and key not in mapped:
            result[key] = canonical[key]
    result["case_id"] = str(result.get("case_id") or meta["case_id"])
    coverage = tlcontract.contract_coverage(result, case)
    result["submission_meta"]["contract_coverage"] = coverage
    return {"result": result, "canonical": canonical, "verification": verification,
            "status": status, "bilingual": bilingual, "review": review,
            "glossary": glossary, "excluded": excluded, "totals": totals,
            "degradations": degradations}


# --------------------------------------------------------------------------- #
# status / checks / degradations
# --------------------------------------------------------------------------- #

def _decide_status(*, translate_blocks: List[Dict[str, Any]], untranslated: List[str],
                   review: List[Dict[str, Any]], degradations: List[Dict[str, Any]],
                   glossary: List[Dict[str, Any]], token_missing: int, numbers_missing: int,
                   citations_missing: int, unknown_tokens: int,
                   manifest: Dict[str, Any]) -> str:
    if not translate_blocks:
        return "failed" if (manifest.get("status") in {"failed", "textless", "encrypted"} or
                            manifest.get("warnings")) else "partial"
    if manifest.get("status") == "failed":
        return "failed"
    blocking = token_missing + numbers_missing + citations_missing + unknown_tokens
    if untranslated or blocking or not glossary:
        return "partial"
    if any(item.get("severity") == "high" for item in review):
        return "partial"
    if degradations:
        return "partial"
    return "complete"


def _status_reason(status: str, untranslated: List[str], review: List[Dict[str, Any]],
                   degradations: List[Dict[str, Any]]) -> str:
    if status == "complete":
        return "every in-scope block translated; glossary, numbers, citations and placeholders all verified"
    parts = []
    if untranslated:
        parts.append(f"{len(untranslated)} block(s) not translated")
    high = [r for r in review if r.get("severity") == "high"]
    if high:
        parts.append(f"{len(high)} block(s) need review for a hard constraint")
    if degradations:
        parts.append(f"{len(degradations)} degradation(s) recorded")
    if not parts:
        medium = [r for r in review if r.get("severity") != "high"]
        if medium:
            parts.append(f"{len(medium)} block(s) with non-blocking findings")
    return "; ".join(parts) or "partial output"


def _excluded_summary(skipped: List[Dict[str, Any]], blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_kind: Dict[str, Dict[str, Any]] = {}
    for block in skipped:
        kind = block.get("kind", "unknown")
        entry = by_kind.setdefault(kind, {"kind": kind, "count": 0,
                                          "reason": block.get("skip_reason", ""),
                                          "locators": []})
        entry["count"] += 1
        if len(entry["locators"]) < 5:
            entry["locators"].append(block.get("locator", ""))
    scope = []
    for entry in by_kind.values():
        scope.append(entry)
    textless = [b for b in blocks if "text layer" in (b.get("skip_reason") or "")]
    if textless:
        scope.append({"kind": "textless-page-blocks", "count": len(textless),
                      "reason": "no text layer on those pages", "locators": []})
    return sorted(scope, key=lambda e: -e["count"])


def _degradations(*, manifest: Dict[str, Any], untranslated: int, glossary: List[Dict[str, Any]],
                  glossary_issues: List[str], consistency: Dict[str, Any],
                  numbers_missing: int, citations_missing: int, token_missing: int,
                  output_issues: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if untranslated:
        out.append({"field": "bilingual", "reason": f"{untranslated} in-scope block(s) have no translation"})
    if not glossary:
        out.append({"field": "glossary", "reason": "no usable glossary was committed; term consistency cannot be guaranteed"})
    if consistency["violations"]:
        out.append({"field": "glossary", "reason":
                    f"{len(consistency['violations'])} block/term pair(s) did not use the committed wording"})
    if token_missing:
        out.append({"field": "verification.placeholder_restore", "reason": f"{token_missing} protected span(s) not returned"})
    if numbers_missing:
        out.append({"field": "verification.marker_preservation", "reason": f"{numbers_missing} number(s) missing from the translation"})
    if citations_missing:
        out.append({"field": "verification.marker_preservation", "reason": f"{citations_missing} citation marker(s) missing"})
    if glossary_issues:
        out.append({"field": "glossary", "reason": "glossary issues: " + "; ".join(glossary_issues[:4])})
    for issue in output_issues[:5]:
        out.append({"field": "batch_output", "reason": issue})
    for warning in (manifest.get("warnings") or [])[:8]:
        out.append({"field": "material", "reason": warning})
    return out


def _build_checks(*, coverage_total: int, coverage_done: int, consistent: Dict[str, Any],
                  token_missing: int, numbers_missing: int, citations_missing: int,
                  unknown_tokens: int) -> List[Dict[str, Any]]:
    checks = [
        {"id": "paragraph_coverage", "ok": coverage_total > 0 and coverage_done == coverage_total,
         "detail": f"{coverage_done}/{coverage_total} in-scope blocks translated"},
        {"id": "glossary_consistency", "ok": bool(consistent["applicable"]) and consistent["rate"] >= 1.0,
         "detail": f"{consistent['satisfied']}/{consistent['applicable']} term applications honoured"},
        {"id": "placeholder_restore", "ok": token_missing == 0 and unknown_tokens == 0,
         "detail": f"{token_missing} missing, {unknown_tokens} unknown placeholder token(s)"},
        {"id": "numeric_preservation", "ok": numbers_missing == 0,
         "detail": f"{numbers_missing} number(s) missing"},
        {"id": "citation_preservation", "ok": citations_missing == 0,
         "detail": f"{citations_missing} citation marker(s) missing"},
    ]
    return checks


def _method_payload(manifest: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "name": "locator-aligned bilingual translation with a committed glossary",
        "version": manifest.get("version", "1.0.0"),
        "steps": [
            "read the material (vendored pure-Python PDF engine, multi-backend fallback)",
            "rebuild reading order, split into paragraph blocks addressed p<page>:b<block>",
            "merge paragraphs that continue across pages or columns",
            "replace protected spans (citations, math, measurements) with [[T#]] placeholders",
            "commit one glossary (source term -> one target form) before translating",
            "translate batch by batch with the batch's own glossary slice injected",
            "restore placeholders, then audit numbers / citation markers / table shape / glossary use",
            "assemble the contract-shaped result.json plus readable bilingual and review artifacts",
        ],
        "alignment_convention": "one block -> one bilingual record; locator = p<page>:b<block> of the source document",
        "status_policy": "complete only when every in-scope block is translated and no hard constraint was violated",
        "excluded_by_design": ["bibliography entries", "running headers/footers", "rotated figure text",
                               "author/affiliation front matter"],
    }


# --------------------------------------------------------------------------- #
# readable artifacts
# --------------------------------------------------------------------------- #

def write_artifacts(bundle: Dict[str, Any], out_dir: str, work: str) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    written: List[str] = []
    result = bundle["result"]
    canonical = bundle["canonical"]

    _write_json(os.path.join(out_dir, "result.json"), result)
    written.append("result.json")

    _write_json(os.path.join(out_dir, "verification.json"), bundle["verification"])
    written.append("verification.json")

    _write_json(os.path.join(out_dir, "glossary.json"), {
        "target_language": canonical["scope"].get("target_language_name", ""),
        "terms": bundle["glossary"],
        "note": "committed glossary: one source term maps to exactly one target form",
    })
    written.append("glossary.json")

    _write_json(os.path.join(out_dir, "blocks.json"), bundle["bilingual"])
    written.append("blocks.json")

    with open(os.path.join(out_dir, "bilingual.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_bilingual_markdown(bundle))
    written.append("bilingual.md")

    with open(os.path.join(out_dir, "needs_review.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_review_markdown(bundle))
    written.append("needs_review.md")

    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_readme_markdown(bundle, work))
    written.append("README.md")

    return written


def _write_json(path: str, payload: Any) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _bilingual_markdown(bundle: Dict[str, Any]) -> str:
    canonical = bundle["canonical"]
    status = bundle["status"]
    totals = bundle["totals"]
    lines = [
        "# 双语对照 · bilingual alignment",
        "",
        f"- case_id: `{canonical['case_id']}`",
        f"- status: **{status}**",
        f"- target language: {canonical['scope'].get('target_language_name', '')}",
        f"- blocks: {totals['blocks_translated']}/{totals['blocks_translatable']} translated",
        f"- glossary terms: {totals['glossary_terms']} · review items: {totals['review_items']}",
        "",
        "段落编号 `p<页>:b<块>` 指回原PDF的页与块；同一段的跨页接续在 `merged_from` 里保留原始段号。",
        "",
    ]
    current = None
    for record in bundle["bilingual"]:
        section = record.get("section") or "(no section)"
        if section != current:
            lines.append(f"## {section}")
            lines.append("")
            current = section
        head = f"### `{record['bid']}` · {record['kind']} · p{record['page']}"
        if record.get("page_end") and record["page_end"] != record["page"]:
            head += f"–{record['page_end']}"
        if record.get("merged_from"):
            head += " · merged " + " + ".join(f"`{loc}`" for loc in record["merged_from"])
        if record.get("needs_review"):
            head += " · **needs review**"
        lines.append(head)
        lines.append("")
        lines.append("**EN** " + _one_line(record["source"]))
        lines.append("")
        lines.append("**ZH** " + (_one_line(record["target"]) if record["target"] else "_(not translated)_"))
        lines.append("")
        if record.get("glossary_terms"):
            lines.append("_terms_: " + ", ".join(record["glossary_terms"][:8]))
            lines.append("")
        if record.get("review"):
            lines.append("_review_: " + "; ".join(record["review"][:4]))
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _one_line(text: str) -> str:
    return re.sub(r"\s*\n\s*", " / ", (text or "").strip())


def _review_markdown(bundle: Dict[str, Any]) -> str:
    review = sorted(bundle["review"], key=lambda r: (SEVERITY_ORDER.get(r.get("severity", "low"), 9), r.get("bid", "")))
    lines = ["# 待人工确认清单 · needs review", ""]
    if not review:
        lines.append("无（no open review item）。所有硬约束（段号覆盖、术语一致、数字/引用保留、占位回填）均已通过。")
        return "\n".join(lines) + "\n"
    lines.append(f"共 {len(review)} 项。每条都能指回原文段落，未自动修补。")
    lines.append("")
    lines.append("| severity | block | section | issue | source excerpt |")
    lines.append("|---|---|---|---|---|")
    for item in review:
        lines.append("| {sev} | `{bid}` | {sec} | {iss} | {src} |".format(
            sev=item.get("severity", ""), bid=item.get("bid", ""),
            sec=_short(item.get("section", "") or "-", 24),
            iss=_short("; ".join(item.get("issues", [])), 160),
            src=_short(item.get("source_excerpt", ""), 90).replace("|", "\\|"),
        ))
    return "\n".join(lines) + "\n"


def _short(text: str, limit: int) -> str:
    flat = re.sub(r"\s+", " ", (text or "").strip()).replace("\n", " ")
    return flat if len(flat) <= limit else flat[:limit - 1] + "…"


def _readme_markdown(bundle: Dict[str, Any], work: str) -> str:
    canonical = bundle["canonical"]
    verification = bundle["verification"]
    lines = [
        "# Run record · pa01 research paper translation",
        "",
        f"- case_id: `{canonical['case_id']}`",
        f"- status: **{bundle['status']}**",
        f"- reason: {bundle['result']['submission_meta'].get('status_reason', '')}",
        f"- source: {canonical['source'].get('file', '?')} · pages {canonical['source'].get('pages', '?')} · backend `{canonical['source'].get('backend', '?')}`",
        f"- blocks: {bundle['totals']['blocks_translated']}/{bundle['totals']['blocks_translatable']} translated "
        f"({bundle['totals']['chars_source']} source chars -> {bundle['totals']['chars_target']} target chars)",
        f"- glossary terms: {bundle['totals']['glossary_terms']}",
        f"- review items: {bundle['totals']['review_items']} "
        f"{verification.get('review_counts', {})}",
        f"- work directory: `{work}`",
        "",
        "## Checks",
        "",
        "| check | ok | detail |",
        "|---|---|---|",
    ]
    for check in verification["checks"]:
        lines.append(f"| {check['id']} | {'yes' if check['ok'] else 'NO'} | {check['detail']} |")
    lines += ["", "## Degradations", ""]
    degradations = bundle["result"]["submission_meta"].get("degradations") or []
    if degradations:
        for item in degradations:
            lines.append(f"- `{item.get('field', '')}`: {item.get('reason', '')}")
    else:
        lines.append("- none")
    lines += ["", "## Files in /app/output", "",
              "`result.json` · contract-shaped result · `bilingual.md` · `glossary.json` · `verification.json` · "
              "`blocks.json` · `needs_review.md` · `README.md`", ""]
    return "\n".join(lines)
