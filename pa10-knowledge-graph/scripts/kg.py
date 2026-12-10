#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kg.py — one command turns the supplied papers into an evidence-bound, queryable graph.

    python3 scripts/kg.py run --case /input/case.json --work /app/work --out /app/output

Default path = 1 tool call. No model step is required for `status=complete`: everything
below is deterministic (entity mentions must be verbatim, relations need an explicit verb
pattern in one sentence, merges need a written basis, queries really execute).

Honesty rules encoded in the output contract between this file and `validate.py`:
  material_gaps   a field the papers do not report  -> "not reported" / null + note, status unaffected
  degradations    a deliverable the run could not produce -> forbids status=complete
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from kglib import align as align_mod          # noqa: E402
from kglib import contract as contract_mod    # noqa: E402
from kglib import extract as extract_mod      # noqa: E402
from kglib import inputs as inputs_mod        # noqa: E402
from kglib import query as query_mod          # noqa: E402
from kglib import validate as validate_mod    # noqa: E402
from kglib.lexicon import vocab               # noqa: E402

SCHEMA_VERSION = "kg-skill/1.0"
ENTITY_TYPES = ["researcher", "material", "method", "task", "metric", "dataset", "conclusion", "concept"]
RELATION_TYPES = ["uses", "compares_with", "outperforms", "improves", "evaluates_on",
                  "based_on", "supports", "contradicts", "reports_value", "concludes_about"]


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #

def _first_existing(paths: list[str]) -> str | None:
    for item in paths:
        if item and Path(item).exists():
            return str(Path(item))
    return None


def resolve_out_dirs(args) -> tuple[str, str]:
    out = args.out or _first_existing(["/app/output", "./output", "./out"]) or "./output"
    work = args.work or _first_existing(["/app/work", "./work"]) or str(Path(out) / "work")
    Path(out).mkdir(parents=True, exist_ok=True)
    Path(work).mkdir(parents=True, exist_ok=True)
    return out, work


# --------------------------------------------------------------------------- #
# graph assembly
# --------------------------------------------------------------------------- #

def _obs_evidence(item: dict) -> dict:
    return {
        "source_id": item["source_id"],
        "paragraph_id": item["paragraph_id"],
        "section": item.get("section") or "",
        "quote": item.get("quote") or "",
        "locator": item["locator"],
        "locator_kind": item.get("locator_kind") or ("jats_paragraph_id" if not item["paragraph_id"].startswith("auto-") else "generated_paragraph_index"),
        "strength": "direct",
        "evidence_kind": "body",
    }


def _cross_paper_metric_conflicts(nodes: list[dict], observations: list[dict]) -> list[dict]:
    """Same metric in two papers: compare only like with like (same measured subject)."""
    by_ref: dict[str, str] = {}
    for node in nodes:
        for name in [node["name"], *(node.get("aliases") or [])]:
            if not name:
                continue
            ref = extract_mod.norm_key(name)
            if ref and (node["type"] == "metric" or node["name"] == name):
                by_ref.setdefault(ref, node["id"])
    per_metric: dict[str, list[dict]] = {}
    for obs in observations:
        nid = obs.get("node")
        if nid:
            per_metric.setdefault(nid, []).append(obs)
    conflicts: list[dict] = []
    for nid, items in sorted(per_metric.items()):
        by_source: dict[str, list[dict]] = {}
        for item in items:
            by_source.setdefault(item["source_id"], []).append(item)
        if len(by_source) < 2:
            continue
        # group by the subject the value was measured on; "" means "subject not stated"
        per_source_subject: dict[str, dict[str, set[str]]] = {}
        for source, entries in by_source.items():
            for entry in entries:
                subject = (entry.get("observed_on") or "").strip().lower()
                per_source_subject.setdefault(source, {}).setdefault(subject, set()).add(entry["value_raw"])
        shared_subjects = set.intersection(*[set(v) for v in per_source_subject.values()]) if per_source_subject else set()
        differing_shared = [
            subject for subject in shared_subjects
            if subject and len({tuple(sorted(per_source_subject[s][subject])) for s in per_source_subject}) > 1
        ]
        fingerprints = {s: sorted({v for vals in subs.values() for v in vals}) for s, subs in per_source_subject.items()}
        if len({tuple(v) for v in fingerprints.values()}) <= 1:
            continue
        node = next(n for n in nodes if n["id"] == nid)
        values_by_source = []
        for source in sorted(fingerprints):
            subs = per_source_subject.get(source, {})
            values_by_source.append({
                "source_id": source,
                "values": fingerprints[source],
                "by_subject": {subj or "(subject not stated)": sorted(vals) for subj, vals in sorted(subs.items())},
                "evidence": [{"paragraph_id": e["paragraph_id"], "locator": e["locator"],
                              "observed_on": e.get("observed_on"), "section": e["section"],
                              "quote": e["quote"][:260]} for e in by_source[source][:2]],
            })
        conflicts.append({
            "id": f"XK{len(conflicts) + 1:03d}",
            "kind": "cross_paper_value_difference",
            "metric": node["name"],
            "node": nid,
            "same_subject": bool(differing_shared),
            "shared_subjects": sorted(s for s in shared_subjects if s),
            "values_by_source": values_by_source,
            "resolution": "kept_separate",
            "note": ("the two papers report different values for the same metric on the same named subject; "
                     "each value stays with its paper" if differing_shared else
                     "the two papers report values for the same metric on different or unreported subjects; "
                     "they are not comparable and are not averaged into one claim"),
        })
    return conflicts


def build_graph(loaded, uncertainties: list[dict], prior_nodes: list[dict] | None) -> tuple[dict, dict]:
    result = extract_mod.extract(loaded.sources, uncertainties)
    aligned = align_mod.align(result["nodes"], loaded.sources, uncertainties, prior_nodes)
    edges, dropped_edges = align_mod.attach_edges(result["edges"], aligned["key_to_id"],
                                                  {n["id"]: n for n in aligned["nodes"]})
    aligned["merges"].extend(result.get("intra_source_merges") or [])

    observations = []
    for obs in result["observations"]:
        node_id = aligned["key_to_id"].get(obs.get("metric_key", ""))
        if not node_id:
            continue
        item = dict(obs)
        item["node"] = node_id
        observations.append(item)

    # observations become graph structure too: "X reported value V on metric M" is exactly
    # what a literature KG is asked for, and it keeps V attached to X, M and the paragraph.
    observation_edges: list[dict] = []
    seen_obs: set[tuple[str, str, str]] = set()
    for item in observations:
        subject = aligned["key_to_id"].get(item.get("observed_on_key") or "")
        metric = item.get("node")
        if not subject or not metric or subject == metric:
            continue
        key = (subject, metric, item["value_raw"])
        if key in seen_obs:
            existing = next(e for e in observation_edges
                            if (e["subject"], e["object"], e["value"]) == key)
            if len(existing["evidence"]) < extract_mod.MAX_EVIDENCE_PER_EDGE:
                existing["evidence"].append(_obs_evidence(item))
            continue
        seen_obs.add(key)
        observation_edges.append({
            "id": "",
            "type": "reports_value",
            "subject": subject,
            "object": metric,
            "subject_name": next((n["name"] for n in aligned["nodes"] if n["id"] == subject), ""),
            "object_name": next((n["name"] for n in aligned["nodes"] if n["id"] == metric), ""),
            "direction": "subject_to_object",
            "direction_rule": "the measured object precedes the metric value in the sentence",
            "polarity": "positive",
            "stance": "author_claim",
            "evidence_strength": "direct",
            "value": item["value_raw"],
            "unit": item.get("unit"),
            "conditions": [{"text": f"{item.get('section') or 'body'} paragraph {item['paragraph_id']}",
                            "locator": item["locator"]}],
            "evidence": [_obs_evidence(item)],
            "confidence": 0.8,
            "sources": [item["source_id"]],
        })
    next_edge = len(edges) + 1
    for item in observation_edges:
        item["id"] = f"E{next_edge:03d}"
        next_edge += 1
    edges.extend(observation_edges)

    xconflicts = _cross_paper_metric_conflicts(aligned["nodes"], observations)
    for item in xconflicts:
        uncertainties.append({
            "id": f"U-{item['id']}",
            "kind": "cross_paper_value_difference",
            "detail": f"指标 {item['metric']} 在两篇论文中取值不同；逐源保留，未合成单一结论",
            "items": [item["id"]],
        })

    conflicts = list(result.get("value_conflicts") or []) + list(aligned["conflicts"]) + xconflicts
    if aligned["conflicts"]:
        uncertainties.append({
            "id": "U-name-conflicts",
            "kind": "same_name_different_object",
            "count": len(aligned["conflicts"]),
            "detail": "同名不同义（缩写展开不同/类型不同）：未合并，保留为两个节点并记录依据",
            "items": [c["id"] for c in aligned["conflicts"]],
        })

    alias_variants = [n["id"] for n in aligned["nodes"] if n.get("aliases") and len(n.get("sources") or []) >= 2]
    if alias_variants:
        uncertainties.append({
            "id": "U-alias-variants",
            "kind": "cross_paper_naming_variant",
            "count": len(alias_variants),
            "detail": "同一对象在两篇论文中使用不同写法（全称/缩写/大小写）；按 written basis 合并，写法全部保留",
            "items": alias_variants[:40],
        })

    low_confidence = [{"node": n["id"], "name": n["name"], "confidence": n["confidence"],
                       "reason": n["confidence_reason"]}
                      for n in aligned["nodes"] if n.get("confidence", 1) < 0.7]
    if low_confidence:
        uncertainties.append({
            "id": "U-low-confidence",
            "kind": "low_confidence_extraction",
            "count": len(low_confidence),
            "detail": "上下文推断出的实体/关系（非全称-缩写定义、非受控词表命中），置信度低于 0.7，需人工复核",
            "items": low_confidence[:20],
        })

    if result["candidates"]:
        mapped = []
        for cand in result["candidates"][:60]:
            mapped.append({
                "subject": aligned["key_to_id"].get(cand["subject"], cand["subject"]),
                "object": aligned["key_to_id"].get(cand["object"], cand["object"]),
                "source_id": cand["source_id"], "paragraph_id": cand["paragraph_id"],
                "reason": cand["reason"], "note": cand["note"],
                "quote": cand["quote"][:300],
            })

    node_by_id = {n["id"]: n for n in aligned["nodes"]}
    for edge in edges:
        if not edge.get("conditions"):
            edge["conditions"] = []
        edge["subject_name"] = node_by_id.get(edge["subject"], {}).get("name", "")
        edge["object_name"] = node_by_id.get(edge["object"], {}).get("name", "")

    type_counts: dict[str, int] = {}
    for node in aligned["nodes"]:
        type_counts[node["type"]] = type_counts.get(node["type"], 0) + 1
    edge_counts: dict[str, int] = {}
    for edge in edges:
        edge_counts[edge["type"]] = edge_counts.get(edge["type"], 0) + 1

    graph = {
        "schema_version": SCHEMA_VERSION,
        "entity_types": ENTITY_TYPES,
        "relation_types": RELATION_TYPES,
        "locator_scheme": {
            "format": "<source_id>#<paragraph_id>:c<char_start>-<char_end>",
            "paragraph_id_kind": "organizer JATS paragraph id (never a PDF page)",
            "note": "paragraph_id comes from the supplied material; a PDF page number is never emitted",
        },
        "nodes": aligned["nodes"],
        "edges": edges,
        "observations": observations,
        "merges": aligned["merges"],
        "conflicts": conflicts,
        "candidate_merges": aligned["candidate_merges"],
        "candidate_relations": mapped if result["candidates"] else [],
        "dropped_edges": dropped_edges,
        "stats": {
            "nodes": len(aligned["nodes"]),
            "edges": len(edges),
            "nodes_by_type": dict(sorted(type_counts.items())),
            "edges_by_type": dict(sorted(edge_counts.items())),
            "shared_nodes": sum(1 for n in aligned["nodes"] if len(n.get("sources") or []) >= 2),
            "merges": len(aligned["merges"]),
            "conflicts": len(conflicts),
            "candidate_merges": len(aligned["candidate_merges"]),
            "candidate_relations": len(result["candidates"]),
            "observations": len(observations),
            "coverage": {"paragraphs": sum(result["paragraph_counts"].values()),
                         "paragraphs_by_source": result["paragraph_counts"]},
        },
    }
    return graph, {"dropped": result["dropped"], "prior_matched": aligned["prior_matched"]}


# --------------------------------------------------------------------------- #
# summary + canonical values
# --------------------------------------------------------------------------- #

def _source_brief(sources: list) -> list[dict]:
    out = []
    for source in sources:
        out.append({
            "source_id": source.source_id,
            "role": source.role,
            "doi": source.meta("doi"),
            "title": source.meta("title"),
            "authors": source.meta("authors") or [],
            "year": source.meta("year"),
            "journal": source.meta("journal"),
            "license": source.meta("license"),
            "sha256": source.meta("sha256"),
            "backend": source.backend,
            "paragraphs": len(source.paragraphs),
            "locator_kind": source.paragraphs[0].locator_kind if source.paragraphs else None,
            "files": source.files,
            "metadata_basis": source.metadata_basis,
            "issues": source.issues,
            "not_reported": [key for key in ("doi", "title", "authors", "year", "license")
                             if source.meta(key) in (None, "", [])],
        })
    return out


def _summary_text(loaded, graph: dict, queries: list[dict], status: str) -> str:
    stats = graph["stats"]
    papers = ", ".join(f"{s.source_id}({s.role})" for s in loaded.sources) or "none"
    answered = sum(1 for q in queries if q.get("status") == "answered")
    lines = [
        f"Knowledge graph built from {len(loaded.sources)} supplied paper(s): {papers}.",
        f"{stats['nodes']} nodes / {stats['edges']} edges; types: "
        + ", ".join(f"{k}={v}" for k, v in stats["nodes_by_type"].items()) + ".",
        f"{stats['shared_nodes']} object(s) appear in both papers with a written merge basis; "
        f"{stats['conflicts']} conflict(s) kept unmerged; {stats['candidate_relations']} co-mention(s) "
        f"recorded as candidates and deliberately not turned into edges.",
        f"{len(queries)} queries executed ({answered} answered, "
        f"{sum(1 for q in queries if q.get('status') == 'no_result')} honestly empty).",
        f"status={status}; every node and edge carries a source_id + paragraph_id + verbatim quote.",
    ]
    return " ".join(lines)


def _entity_list(graph: dict, etype: str) -> list[dict]:
    return [{"id": n["id"], "name": n["name"], "type": n["type"], "sources": n.get("sources"),
             "confidence": n.get("confidence"), "aliases": n.get("aliases")}
            for n in graph["nodes"] if n["type"] == etype]


def canonical_values(loaded, graph: dict, queries: list[dict], uncertainties: list[dict],
                     status: str, backend: list[str], delta: dict | None) -> dict:
    stats = graph["stats"]
    values: dict[str, Any] = {
        "case_id": loaded.case_id or "case",
        "status": status,
        "knowledge_graph": graph,
        "nodes": graph["nodes"],
        "edges": graph["edges"],
        "schema": {"entity_types": ENTITY_TYPES, "relation_types": RELATION_TYPES,
                   "locator_scheme": graph["locator_scheme"], "schema_version": SCHEMA_VERSION},
        "entity_types": ENTITY_TYPES,
        "relation_types": RELATION_TYPES,
        "evidence": ([{"node": n["id"], **e} for n in graph["nodes"] for e in (n.get("evidence") or [])]
                     + [{"edge": e["id"], **ev} for e in graph["edges"] for ev in (e.get("evidence") or [])]),
        "queries": queries,
        "sources": _source_brief(loaded.sources),
        "identifiers": [{"source_id": s.source_id, "doi": s.meta("doi")} for s in loaded.sources],
        "doi_list": [s.meta("doi") for s in loaded.sources if s.meta("doi")],
        "uncertainties": uncertainties,
        "conflicts": graph["conflicts"],
        "merges": [{"id": f"M{i:03d}", **m} for i, m in enumerate(graph["merges"], start=1)],
        "candidate_merges": graph["candidate_merges"],
        "candidate_relations": graph["candidate_relations"],
        "stats": stats,
        "summary": _summary_text(loaded, graph, queries, status),
        "topic": loaded.case.get("topic") or loaded.case.get("theme") or None,
        "title": (loaded.sources[0].meta("title") if loaded.sources else None),
        "authors": (loaded.sources[0].meta("authors") if loaded.sources else []) or [],
        "year": (loaded.sources[0].meta("year") if loaded.sources else None),
        "backend": backend,
        "method_list": _entity_list(graph, "method"),
        "metric_list": _entity_list(graph, "metric"),
        "dataset_list": _entity_list(graph, "dataset"),
        "task_list": _entity_list(graph, "task"),
        "researcher_list": _entity_list(graph, "researcher"),
        "conclusion_list": _entity_list(graph, "conclusion"),
        "material_list": _entity_list(graph, "material"),
        "material_gaps": [],
        "limitations": [
            "entity recall is bounded by the shipped vocabulary plus in-text definitions; a real object "
            "that is never named through those routes is not in the graph (absence is not a claim of absence)",
            "relations are sentence-level and verb-pattern based; a relation stated across sentences is missing "
            "rather than guessed",
            "the two papers are never combined into one numeric conclusion: every value stays with its paper",
        ],
        "degradations": [],
        "delta": delta or {},
        "notes": loaded.notes,
        "run": {},
    }
    return values


# --------------------------------------------------------------------------- #
# outputs
# --------------------------------------------------------------------------- #

def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                    encoding="utf-8")


def _readme(loaded, graph: dict, queries: list[dict], validation: dict, status: str,
            elapsed: float, args) -> str:
    lines = [
        "# Knowledge graph run",
        "",
        f"- status: **{status}**",
        f"- case: `{loaded.case_id}`",
        f"- input: `{loaded.case_path}`",
        f"- wall clock: {elapsed:.1f}s",
        f"- command: `python3 scripts/kg.py run --case {loaded.case_path} --out {args.out}`",
        "",
        "## Papers",
        "",
    ]
    for source in loaded.sources:
        lines.append(f"- `{source.source_id}` ({source.role}) — {source.meta('title') or 'title not reported'}"
                     f"; doi={source.meta('doi') or 'not reported'}; {len(source.paragraphs)} paragraphs"
                     f"; backend={source.backend}")
    stats = graph["stats"]
    lines += [
        "",
        "## Graph",
        "",
        f"- nodes: {stats['nodes']} ({', '.join(f'{k}={v}' for k, v in stats['nodes_by_type'].items()) or 'none'})",
        f"- edges: {stats['edges']} ({', '.join(f'{k}={v}' for k, v in stats['edges_by_type'].items()) or 'none'})",
        f"- shared by both papers: {stats['shared_nodes']}",
        f"- merges with written basis: {stats['merges']}, conflicts kept unmerged: {stats['conflicts']}",
        f"- co-mentions refused as evidence: {stats['candidate_relations']}",
        "",
        "## Queries",
        "",
    ]
    for query in queries:
        lines.append(f"- `{query['id']}` [{query['status']}] {query['question']}")
        if query.get("answer"):
            lines.append(f"  - answer: {str(query['answer'])[:300]}")
        if query.get("limitations"):
            lines.append(f"  - limits: {'; '.join(str(x) for x in query['limitations'])[:300]}")
    lines += [
        "",
        "## Checks",
        "",
        f"- validation ok: {validation['ok']}",
        f"- violations: {len(validation['violations'])}",
        f"- warnings: {len(validation['warnings'])}",
    ]
    for key, value in (validation.get("metrics") or {}).items():
        if isinstance(value, dict):
            lines.append(f"- {key}: " + ", ".join(f"{k}={v}" for k, v in value.items()))
        else:
            lines.append(f"- {key}: {value}")
    lines += ["", "Locators are `<source_id>#<JATS paragraph id>:c<start>-<end>`. No PDF page number is used.",
              "This file is a run record, not a formal case answer."]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #

def cmd_run(args) -> int:
    started = time.time()
    out_dir, work_dir = resolve_out_dirs(args)
    loaded = inputs_mod.load_inputs(args.case, args.input)
    uncertainties: list[dict] = []
    backends: list[str] = sorted({s.backend for s in loaded.sources}) or ["none"]

    delivery_degradations: list[dict] = []
    if not loaded.sources:
        delivery_degradations.append({"field": "knowledge_graph", "kind": "no_material",
                                      "reason": "no source material could be read"})
    elif len([s for s in loaded.sources if s.paragraphs]) < 2:
        delivery_degradations.append({
            "field": "cross_paper_alignment", "kind": "single_source",
            "reason": "fewer than two readable papers; cross-paper alignment and shared-node merges "
                      "cannot be produced"})

    for source in loaded.sources:
        for issue in source.issues:
            uncertainties.append({"id": f"U-meta-{source.source_id}", "kind": "metadata_gap",
                                  "source_id": source.source_id, "detail": issue,
                                  "note": "recorded as not reported; no value invented"})

    prior_nodes = None
    if args.prior_graph and Path(args.prior_graph).is_file():
        try:
            prior = json.loads(Path(args.prior_graph).read_text(encoding="utf-8"))
            prior_nodes = prior.get("nodes") if isinstance(prior, dict) else None
        except Exception:  # noqa: BLE001
            prior_nodes = None

    graph, extra = build_graph(loaded, uncertainties, prior_nodes)
    if extra.get("dropped"):
        uncertainties.append({"id": "U-dropped", "kind": "dropped_nodes",
                              "count": len(extra["dropped"]),
                              "detail": "节点创建后没有可用提及，已丢弃（不进入结果）"})

    delta = None
    if prior_nodes:
        kept = sum(1 for n in graph["nodes"] if n["id"] in {p.get("id") for p in prior_nodes})
        delta = {
            "prior_nodes": len(prior_nodes),
            "kept_ids": kept,
            "added": len(graph["nodes"]) - kept,
            "conflicts": graph["conflicts"],
            "note": "existing node ids are preserved; new objects are appended with fresh ids",
        }
        if kept < len(prior_nodes):
            delta["missing_from_prior"] = len(prior_nodes) - kept

    queries = query_mod.run_queries(graph, loaded.questions, loaded.notes)

    values = canonical_values(loaded, graph, queries, uncertainties, "pending", backends, delta)
    contract = contract_mod.normalize_contract(loaded.case)
    filled, fill_degradations, mapping = contract_mod.fill_contract(contract, values)
    remaining = contract_mod.remaining_values(values, mapping)

    delivery_degradations.extend(fill_degradations)

    # ---- decide status before assembling (honesty first) ----
    paragraphs_index = {(p.source_id, p.paragraph_id): p for s in loaded.sources for p in s.paragraphs}
    pre_nodes = [e for n in graph["nodes"] for e in (n.get("evidence") or [])]
    pre_edges = [e for edge in graph["edges"] for e in (edge.get("evidence") or [])]
    pre_check = validate_mod.check_evidence(pre_nodes + pre_edges, paragraphs_index)
    executed = [q for q in queries if q.get("executed")]

    if not graph["nodes"]:
        status = "failed"
    elif delivery_degradations or pre_check["hit_rate"] < 1.0 or len(executed) < 3:
        status = "partial"
    else:
        status = "complete"
    values["status"] = status
    if status != "complete" and not delivery_degradations:
        delivery_degradations.append({"field": "status", "kind": "quality_gate",
                                      "reason": f"status={status}: evidence hit rate {pre_check['hit_rate']}, "
                                                f"queries {len(executed)}"})

    # ---- assemble result.json ----
    result: dict[str, Any] = {}
    if contract.fields:
        result.update(filled)
    result["case_id"] = values["case_id"]
    top_extra = {
        "status": status,
        "uncertainties": uncertainties,
        "knowledge_graph": graph,
        "queries": queries,
        "sources": values["sources"],
        "conflicts": graph["conflicts"],
        "material_gaps": values["material_gaps"],
    }
    if not contract.fields or contract.additional_properties:
        for key, value in top_extra.items():
            if key not in result:
                result[key] = value
        result["summary"] = values["summary"]
    meta = {
        "case_id": values["case_id"],
        "status": status,
        "sources": values["sources"],
        "degradations": delivery_degradations,
        "material_gaps": values["material_gaps"],
        "uncertainties": uncertainties,
        "run": {"backend": backends, "input_dir": loaded.input_dir,
                "files_seen": loaded.files_seen, "notes": loaded.notes,
                "case_path": loaded.case_path},
        "contract_shape": contract.raw_shape,
        "contract_warnings": contract.warnings,
        "contract_mapping": mapping,
        "stats": graph["stats"],
        "schema_version": SCHEMA_VERSION,
        "delta": delta,
        "canonical": {} if contract.additional_properties else {k: values[k] for k in contract_mod.CANONICAL_KEYS if k in values},
    }
    result["submission_meta"] = meta

    # ---- outputs ----
    graph_export = dict(graph)
    graph_export["sources"] = values["sources"]
    _write_json(Path(out_dir) / "result.json", result)
    _write_json(Path(out_dir) / "knowledge_graph.json", graph_export)
    _write_json(Path(out_dir) / "queries.json", {"case_id": values["case_id"], "queries": queries})
    _write_json(Path(out_dir) / "sources.json", {"case_id": values["case_id"],
                                                "sources": values["sources"],
                                                "corpus_manifest": loaded.manifest,
                                                "files_seen": loaded.files_seen,
                                                "notes": loaded.notes})
    _write_json(Path(work_dir) / "observations.json", {"observations": graph["observations"]})

    # ---- validate ----
    contract_fields = []
    for spec in contract.fields:
        value = result.get(spec.path)
        contract_fields.append({"field": spec.path, "type": spec.type, "required": spec.required,
                                "filled": value})
    validation = validate_mod.validate(result, graph, queries, loaded.sources, paragraphs_index,
                                       contract_fields, delivery_degradations)
    validation["case_id"] = values["case_id"]
    validation["verdict"] = "PASS" if validation["ok"] else "FAIL"
    validation["result_sha256"] = hashlib.sha256(
        json.dumps(result, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    _write_json(Path(out_dir) / "validation_report.json", validation)

    elapsed = time.time() - started
    _write_json(Path(work_dir) / "run_metrics.json",
                {"elapsed_seconds": round(elapsed, 2), "status": status,
                 "queries": len(queries), "nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
                 "evidence_records": len(pre_nodes) + len(pre_edges)})
    (Path(out_dir) / "README.md").write_text(
        _readme(loaded, graph, queries, validation, status, elapsed, args), encoding="utf-8")

    print(f"status={status} nodes={len(graph['nodes'])} edges={len(graph['edges'])} "
          f"queries={len(queries)} shared={graph['stats']['shared_nodes']} "
          f"conflicts={len(graph['conflicts'])} validation={'PASS' if validation['ok'] else 'FAIL'}")
    for violation in validation["violations"][:8]:
        print(f"  violation: {violation.get('code')} {str(violation.get('detail'))[:160]}")
    print(f"out={out_dir}")
    return 0 if status in {"complete", "partial"} else 1


def cmd_probe(args) -> int:
    loaded = inputs_mod.load_inputs(args.case, args.input)
    print(json.dumps({
        "case_path": loaded.case_path,
        "case_id": loaded.case_id,
        "input_dir": loaded.input_dir,
        "contract_shape": (contract_mod.normalize_contract(loaded.case).raw_shape),
        "questions": loaded.questions,
        "files_seen": loaded.files_seen,
        "sources": _source_brief(loaded.sources),
        "notes": loaded.notes,
        "pdf_backends_probed_in_order": ["pdftotext", "pymupdf", "pdfplumber", "pypdf", "minipdf"],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_selfcheck(args) -> int:
    out = Path(args.out or "/app/output")
    result_path = out / "result.json"
    graph_path = out / "knowledge_graph.json"
    if not result_path.is_file() or not graph_path.is_file():
        print(f"missing outputs under {out}", file=sys.stderr)
        return 2
    result = json.loads(result_path.read_text(encoding="utf-8"))
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    report = json.loads((out / "validation_report.json").read_text(encoding="utf-8")) \
        if (out / "validation_report.json").is_file() else {}
    print(json.dumps({
        "case_id": result.get("case_id"),
        "status": (result.get("submission_meta") or {}).get("status") or result.get("status"),
        "validation_ok": report.get("ok"),
        "violations": len(report.get("violations") or []),
        "warnings": len(report.get("warnings") or []),
        "nodes": len(graph.get("nodes") or []),
        "edges": len(graph.get("edges") or []),
        "metrics": report.get("metrics"),
    }, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 1


def cmd_graph(args) -> int:
    path = Path(args.graph or (Path(args.out or "/app/output") / "knowledge_graph.json"))
    if not path.is_file():
        print(f"no graph at {path}", file=sys.stderr)
        return 2
    graph = json.loads(path.read_text(encoding="utf-8"))
    print(json.dumps(graph.get("stats", {}), ensure_ascii=False, indent=2))
    for node in (graph.get("nodes") or [])[: args.limit]:
        print(f"{node['id']} [{node['type']}] {node['name']}  evidence={len(node.get('evidence') or [])}")
    return 0


def cmd_query(args) -> int:
    path = Path(args.graph or (Path(args.out or "/app/output") / "knowledge_graph.json"))
    if not path.is_file():
        print(f"no graph at {path}", file=sys.stderr)
        return 2
    graph = json.loads(path.read_text(encoding="utf-8"))
    results = query_mod.run_queries(graph, [args.question] if args.question else [])
    print(json.dumps([r for r in results if r.get("source") == "case"] or results, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evidence-bound knowledge graph builder")
    sub = parser.add_subparsers(dest="command")

    def common(p):
        p.add_argument("--case", default=None, help="path to case.json (auto-detected when omitted)")
        p.add_argument("--input", default=None, help="case input directory")
        p.add_argument("--out", default=None, help="output directory (default /app/output)")
        p.add_argument("--work", default=None, help="work directory (default /app/work)")
        p.add_argument("--prior-graph", default=None, help="existing knowledge_graph.json for incremental update")

    run = sub.add_parser("run", help="build the graph and write all deliverables")
    common(run)
    run.set_defaults(func=cmd_run)

    probe = sub.add_parser("probe", help="show what would be read, without writing")
    common(probe)
    probe.set_defaults(func=cmd_probe)

    selfcheck = sub.add_parser("selfcheck", help="re-check an existing output directory")
    selfcheck.add_argument("--out", default=None)
    selfcheck.set_defaults(func=cmd_selfcheck)

    graph = sub.add_parser("graph", help="print graph statistics and nodes")
    graph.add_argument("--graph", default=None)
    graph.add_argument("--out", default=None)
    graph.add_argument("--limit", type=int, default=40)
    graph.set_defaults(func=cmd_graph)

    query = sub.add_parser("query", help="run one ad-hoc question against the exported graph")
    query.add_argument("--graph", default=None)
    query.add_argument("--out", default=None)
    query.add_argument("--question", default=None)
    query.set_defaults(func=cmd_query)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
