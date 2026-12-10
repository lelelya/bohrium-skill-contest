# -*- coding: utf-8 -*-
"""validate — the checks that make "complete" mean something.

Every check here is mechanical: a locator either resolves to a real paragraph and a verbatim
quote, or it does not. The report separates three things reviewers care about:

  * verifiability — can each node/edge be traced back to a paragraph and an exact quote?
  * honesty      — is `complete` free of delivery degradations, and are conflicts kept?
  * coverage     — are the declared entity types, evidence fields and queries present?
"""
from __future__ import annotations

import re
from typing import Any

LOCATOR_RE = re.compile(r"^(?P<source>[^#\s]+)#(?P<pid>[^:\s]+):c(?P<start>\d+)-(?P<end>\d+)$")
FORBIDDEN_PAGE_KEYS = {"page", "page_number", "page_no", "pdf_page", "pages", "pageno", "page_index"}


def _flat(text: str) -> str:
    """Lowercase and collapse all whitespace (incl. NBSP) for containment checks."""
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def parse_locator(locator: str) -> tuple[str, str, int, int] | None:
    if not isinstance(locator, str):
        return None
    match = LOCATOR_RE.match(locator.strip())
    if not match:
        return None
    start, end = int(match.group("start")), int(match.group("end"))
    if end < start:
        return None
    return match.group("source"), match.group("pid"), start, end


def _walk_keys(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(str(key).lower())
            _walk_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            _walk_keys(item, found)


def check_evidence(items: list[dict], paragraphs: dict[tuple[str, str], Any]) -> dict:
    total = 0
    resolvable = 0
    verbatim = 0
    problems: list[dict] = []
    for item in items:
        total += 1
        locator = item.get("locator")
        parsed = parse_locator(locator)
        if not parsed:
            problems.append({"code": "malformed_locator", "locator": locator})
            continue
        source_id, pid, start, end = parsed
        para = paragraphs.get((source_id, pid))
        if para is None:
            problems.append({"code": "unknown_paragraph", "locator": locator})
            continue
        resolvable += 1
        quote = item.get("quote") or ""
        if not quote:
            problems.append({"code": "empty_quote", "locator": locator})
            continue
        if para.text[start:end] == quote:
            verbatim += 1
        elif quote in para.text:
            problems.append({"code": "span_mismatch_but_quote_present", "locator": locator})
            verbatim += 1
        else:
            problems.append({"code": "quote_not_in_paragraph", "locator": locator,
                             "quote_head": quote[:80]})
    return {"total": total, "resolvable": resolvable, "verbatim": verbatim,
            "hit_rate": round(verbatim / total, 4) if total else 0.0,
            "problems": problems[:20], "problem_count": len(problems)}


def validate(result: dict, graph: dict, queries: list[dict], sources: list,
             paragraphs: dict[tuple[str, str], Any], contract_fields: list[dict],
             delivery_degradations: list[dict]) -> dict:
    violations: list[dict] = []
    warnings: list[dict] = []
    metrics: dict[str, Any] = {}

    meta = result.get("submission_meta") or {}
    status = str(meta.get("status") or result.get("status") or "")
    case_id = str(meta.get("case_id") or result.get("case_id") or "")
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []

    # ---- case id ----
    if not case_id:
        violations.append({"code": "missing_case_id", "detail": "case_id is empty"})

    # ---- entity / relation evidence ----
    node_evidence = [e for node in nodes for e in (node.get("evidence") or [])]
    edge_evidence = [e for edge in edges for e in (edge.get("evidence") or [])]
    node_check = check_evidence(node_evidence, paragraphs)
    edge_check = check_evidence(edge_evidence, paragraphs)
    metrics["node_evidence"] = {k: v for k, v in node_check.items() if k != "problems"}
    metrics["edge_evidence"] = {k: v for k, v in edge_check.items() if k != "problems"}
    if node_check["problems"]:
        violations.extend(node_check["problems"][:6])
    if edge_check["problems"]:
        violations.extend(edge_check["problems"][:6])
    if nodes and node_check["hit_rate"] < 1.0:
        violations.append({"code": "node_evidence_unverified",
                           "detail": f"hit_rate={node_check['hit_rate']}"})
    if edges and edge_check["hit_rate"] < 1.0:
        violations.append({"code": "edge_evidence_unverified",
                           "detail": f"hit_rate={edge_check['hit_rate']}"})

    nodes_without_evidence = [n.get("id") for n in nodes if not (n.get("evidence") or [])]
    edges_without_evidence = [e.get("id") for e in edges if not (e.get("evidence") or [])]
    if nodes_without_evidence:
        violations.append({"code": "node_without_evidence", "detail": nodes_without_evidence[:7]})
    if edges_without_evidence:
        violations.append({"code": "edge_without_evidence", "detail": edges_without_evidence[:7]})

    # ---- entity really appears in its own quote ----
    ungrounded = []
    for node in nodes:
        surfaces = [node.get("name") or ""] + list(node.get("aliases") or [])
        quotes = _flat(" ".join((e.get("quote") or "") for e in (node.get("evidence") or [])))
        if not any(s and _flat(s) in quotes for s in surfaces if len(s) >= 2):
            ungrounded.append({"node": node.get("id"), "name": node.get("name")})
    metrics["ungrounded_nodes"] = len(ungrounded)
    metrics["entity_occurrence_rate"] = round(1 - len(ungrounded) / len(nodes), 4) if nodes else 0.0
    if ungrounded:
        violations.append({"code": "node_not_in_own_evidence", "detail": ungrounded[:6]})

    # ---- merge decisions must have a written basis ----
    merges = graph.get("merges") or []
    no_basis = [m for m in merges if not (m.get("basis") or "").strip()]
    no_evidence = [m for m in merges if not (m.get("evidence") or [])]
    shared_nodes = [n for n in nodes if len(n.get("sources") or []) >= 2]
    silent = [n.get("id") for n in shared_nodes if not (n.get("merge_basis") or [])]
    metrics["merges"] = len(merges)
    metrics["merged_nodes"] = len(shared_nodes)
    metrics["merge_without_basis"] = len(no_basis) + len(silent)
    if no_basis or silent:
        violations.append({"code": "merge_without_basis",
                           "detail": (no_basis + [{"node": i} for i in silent])[:6]})
    if no_evidence:
        warnings.append({"code": "merge_without_evidence", "detail": len(no_evidence)})

    # ---- conflicts / no silent cross-paper value merge ----
    conflicts = graph.get("conflicts") or []
    q2 = next((q for q in queries if q.get("id") == "Q2"), {})
    q2_metrics = {row.get("metric") for row in (q2.get("rows") or []) if isinstance(row, dict)}
    differing = []
    for node in nodes:
        if node.get("type") != "metric" or len(node.get("sources") or []) < 2:
            continue
        values = set()
        for row in q2.get("rows") or []:
            if row.get("metric") == node.get("name"):
                for item in row.get("values_by_source") or []:
                    values.update(item.get("values") or [])
        if len(values) > 1:
            differing.append(node.get("name"))
            if node.get("name") not in q2_metrics:
                violations.append({"code": "silent_cross_paper_merge",
                                   "detail": f"{node.get('name')} has different values per paper but no per-source record"})
    metrics["conflicts"] = len(conflicts)
    metrics["cross_paper_value_differences"] = len(differing)

    # ---- queries ----
    executed = [q for q in queries if q.get("executed")]
    with_rows = [q for q in executed if q.get("status") == "answered" and (q.get("rows") or q.get("answer"))]
    no_result = [q for q in executed if q.get("status") == "no_result"]
    metrics["queries_executed"] = len(executed)
    metrics["queries_answered"] = len(with_rows)
    metrics["queries_no_result"] = len(no_result)
    metrics["queries_total"] = len(queries)
    if len(executed) < 3:
        violations.append({"code": "fewer_than_three_queries", "detail": len(executed)})
    for query in executed:
        for evidence in query.get("evidence") or []:
            if isinstance(evidence, dict) and evidence.get("locator"):
                if parse_locator(evidence["locator"]) is None:
                    violations.append({"code": "query_evidence_malformed", "detail": query.get("id")})
        for row in query.get("rows") or []:
            if isinstance(row, dict):
                for evidence in row.get("evidence") or []:
                    if isinstance(evidence, dict) and evidence.get("locator") and parse_locator(evidence["locator"]) is None:
                        violations.append({"code": "query_evidence_malformed", "detail": query.get("id")})

    # ---- paragraph ids are JATS ids, never PDF pages ----
    keys: set[str] = set()
    _walk_keys(result, keys)
    bad_keys = sorted(keys & FORBIDDEN_PAGE_KEYS)
    if bad_keys:
        violations.append({"code": "page_field_present", "detail": bad_keys})
    known_pids = {pid for (_, pid) in paragraphs}
    page_like = [pid for pid in known_pids if re.fullmatch(r"p\d{1,4}", pid or "")]
    if page_like:
        warnings.append({"code": "page_like_paragraph_ids", "detail": page_like[:5]})

    # ---- contract coverage ----
    contract_missing = [f for f in contract_fields if f.get("filled") is None]
    metrics["contract_fields"] = len(contract_fields)
    metrics["contract_filled"] = len(contract_fields) - len(contract_missing)
    if contract_missing:
        warnings.append({"code": "contract_fields_null", "detail": [f["field"] for f in contract_missing][:8]})
    if delivery_degradations:
        warnings.append({"code": "delivery_degradations", "detail": len(delivery_degradations),
                         "note": "honest degradations are data, not defects; they only forbid status=complete"})

    # ---- honesty: complete must be clean ----
    if status == "complete" and (delivery_degradations or contract_missing):
        violations.append({"code": "dishonest_complete",
                           "detail": f"{len(delivery_degradations)} degradation(s), {len(contract_missing)} null field(s)"})
    if status not in {"complete", "partial", "failed"}:
        violations.append({"code": "unknown_status", "detail": status})
    if status == "failed" and nodes:
        warnings.append({"code": "failed_with_nodes", "detail": len(nodes)})

    ok = not violations
    return {
        "ok": ok,
        "violations": violations,
        "warnings": warnings,
        "metrics": metrics,
        "status": status,
        "complete_requirements": {
            "at_least_one_source": bool(sources),
            "at_least_one_node": bool(nodes),
            "all_node_evidence_verbatim": node_check["hit_rate"] >= 1.0 if nodes else False,
            "all_edges_have_evidence": not edges_without_evidence,
            "merge_basis_written": not (no_basis or silent),
            "three_queries_executed": len(executed) >= 3,
            "no_delivery_degradation": not delivery_degradations,
            "no_null_contract_field": not contract_missing,
        },
    }
