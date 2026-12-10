# -*- coding: utf-8 -*-
"""query — queries that really run over the graph and really return evidence.

Three built-in questions are always executed (the task requires at least three real
queries with results and evidence), plus one graph inventory query. If the case itself
declares questions, those are answered too, by matching the question against node names /
aliases and dispatching on the question's intent. A question that cannot be grounded ends
as `no_result` with the reason and with what was searched — never as an invented answer.
"""
from __future__ import annotations

import re
from typing import Any

STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "is", "are", "was", "were",
    "what", "which", "how", "why", "does", "do", "did", "with", "by", "from", "that", "this",
    "there", "any", "between", "both", "papers", "paper", "two", "each", "per", "it", "its",
    "can", "could", "should", "would", "please", "give", "show", "list", "find", "using", "use",
    "about", "into", "as", "at", "we", "our", "their", "they", "be", "been", "has", "have",
}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9][a-z0-9\-]+", (text or "").lower()) if t not in STOPWORDS]


def _node_tokens(node: dict) -> set[str]:
    text = " ".join([node.get("name", "")] + list(node.get("aliases") or []))
    return set(_tokens(text))


def _match_nodes(question: str, nodes: list[dict], limit: int = 6) -> list[tuple[dict, float]]:
    low = question.lower()
    q_tokens = set(_tokens(question))
    scored: list[tuple[dict, float]] = []
    for node in nodes:
        name = (node.get("name") or "").lower()
        aliases = [a.lower() for a in node.get("aliases") or []]
        score = 0.0
        for surface in [name] + aliases:
            if len(surface) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(surface)}(?![a-z0-9])", low):
                score = max(score, 1.0 + min(len(surface), 40) / 100)
        if score == 0.0:
            overlap = q_tokens & _node_tokens(node)
            if overlap:
                score = len(overlap) / max(1, len(_node_tokens(node)))
        if score > 0:
            scored.append((node, round(score, 2)))
    scored.sort(key=lambda pair: (-pair[1], pair[0].get("id", "")))
    return scored[:limit]


def _evidence_of(node: dict, limit: int = 3) -> list[dict]:
    return list(node.get("evidence") or [])[:limit]


def _answer_text(rows: list[str], fallback: str) -> str:
    return "; ".join(rows) if rows else fallback


def _by_source_observations(observations: list[dict], node_ids: set[str]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for obs in observations:
        nid = obs.get("node") or obs.get("metric_node")
        if not nid or nid not in node_ids:
            continue
        grouped.setdefault(nid, []).append(obs)
    return grouped


def _adjacency(edges: list[dict]) -> dict[str, list[tuple[str, dict]]]:
    adj: dict[str, list[tuple[str, dict]]] = {}
    for edge in edges:
        adj.setdefault(edge["subject"], []).append((edge["object"], edge))
        adj.setdefault(edge["object"], []).append((edge["subject"], edge))
    return adj


def _shortest_path(adj: dict[str, list[tuple[str, dict]]], start: str, goal: str, max_hops: int = 3) -> list[dict] | None:
    if start == goal:
        return []
    frontier: list[tuple[str, list[dict]]] = [(start, [])]
    seen = {start}
    for _ in range(max_hops):
        next_frontier: list[tuple[str, list[dict]]] = []
        for node, path in frontier:
            for neighbour, edge in adj.get(node, []):
                if neighbour in seen:
                    continue
                new_path = path + [edge]
                if neighbour == goal:
                    return new_path
                seen.add(neighbour)
                next_frontier.append((neighbour, new_path))
        frontier = next_frontier
        if not frontier:
            break
    return None


def run_queries(graph: dict, questions: list[str], case_notes: list[dict] | None = None) -> list[dict]:
    nodes = graph["nodes"]
    edges = graph["edges"]
    node_by_id = {n["id"]: n for n in nodes}
    observations = graph.get("observations") or []
    per_metric = _by_source_observations(observations, set(node_by_id))
    results: list[dict] = []

    # ---- Q1: cross-paper alignment ----
    shared = [n for n in nodes if len(n.get("sources") or []) >= 2]
    shared.sort(key=lambda n: (-len(n.get("sources") or []), -n.get("occurrences", 0), n["id"]))
    rows = []
    q1_evidence: list[dict] = []
    seen_locator: set[str] = set()
    for node in shared[:25]:
        basis = sorted({b.get("basis", "") for b in node.get("merge_basis") or []}) or ["unknown"]
        node_evidence = [{"source_id": e.get("source_id"), "paragraph_id": e.get("paragraph_id"),
                          "locator": e.get("locator"), "quote": (e.get("quote") or "")[:220]}
                         for e in _evidence_of(node, 3)]
        for item in node_evidence:
            if item.get("locator") and item["locator"] not in seen_locator:
                seen_locator.add(item["locator"])
                q1_evidence.append({"node": node["id"], **item})
        rows.append({
            "node": node["id"], "name": node["name"], "type": node["type"],
            "merge_basis": basis,
            "evidence": node_evidence,
        })
    results.append({
        "id": "Q1",
        "question": "Which objects appear in both papers, and on what basis were they merged?",
        "question_zh": "两篇论文共同出现了哪些对象，合并依据是什么？",
        "source": "builtin",
        "executed": True,
        "method": "scan merged nodes whose sources list contains both papers",
        "status": "answered" if rows else "no_result",
        "answer": _answer_text([f"{r['name']} ({r['type']}; {','.join(r['merge_basis'])})" for r in rows[:8]],
                               "no object is shared by both papers in this material"),
        "rows": rows,
        "evidence": q1_evidence[:12],
        "subgraph": {"nodes": [r["node"] for r in rows]},
        "limitations": [] if rows else [
            "no node was found in both papers; alias merging needs an in-text expansion, an alias "
            "statement, or an identical surface form with the same type"],
        "undetermined": [],
    })

    # ---- Q2: metric values per paper ----
    metric_rows = []
    for node in nodes:
        obs = per_metric.get(node["id"])
        if not obs or node.get("type") != "metric":
            continue
        by_source: dict[str, list[dict]] = {}
        for item in obs:
            by_source.setdefault(item["source_id"], []).append(item)
        values = {src: sorted({(o.get("observed_on") or "", o["value_raw"]) for o in items})
                  for src, items in by_source.items()}
        agree = len({frozenset(v) for v in values.values()}) <= 1
        metric_rows.append({
            "node": node["id"], "metric": node["name"],
            "values_by_source": [
                {"source_id": src, "values": [f"{val}" + (f" on {on}" if on else "") for on, val in values[src]],
                 "evidence": [{"paragraph_id": o["paragraph_id"], "locator": o["locator"],
                               "observed_on": o.get("observed_on"),
                               "quote": (o["quote"] or "")[:220]} for o in by_source[src][:2]]}
                for src in sorted(values)],
            "agreement": "same_value_and_subject" if agree else "kept_separate",
            "note": "" if agree else "values differ across (or within) papers, or were measured on different "
                                     "subjects; kept per source and per subject, never averaged into one conclusion",
        })
    metric_rows.sort(key=lambda r: (-len(r["values_by_source"]), r["metric"]))
    q2_evidence: list[dict] = []
    seen_locator: set[str] = set()
    for row in metric_rows[:25]:
        for source in row["values_by_source"]:
            for item in source.get("evidence") or []:
                if item.get("locator") and item["locator"] not in seen_locator:
                    seen_locator.add(item["locator"])
                    q2_evidence.append({"metric": row["metric"], "source_id": source["source_id"], **item})
    results.append({
        "id": "Q2",
        "question": "What value does each paper report for a metric, and do the papers agree?",
        "question_zh": "每个指标在两篇论文中分别报了什么值，是否一致？",
        "source": "builtin",
        "executed": True,
        "method": "metric node x numeric observation, grouped by source_id and paragraph_id",
        "status": "answered" if metric_rows else "no_result",
        "answer": _answer_text(
            [f"{r['metric']}: " + ", ".join(f"{v['source_id']}=" + ",".join(v["values"][:6])
                                            + ("…" if len(v["values"]) > 6 else "")
                                            for v in r["values_by_source"])
             for r in metric_rows[:8]],
            "no metric-value pair could be bound to a paragraph in this material"),
        "rows": metric_rows[:25],
        "evidence": q2_evidence[:12],
        "subgraph": {"nodes": [r["node"] for r in metric_rows[:25]]},
        "limitations": [] if metric_rows else [
            "a value is only recorded when a metric term and a number sit in the same sentence and "
            "within 90 characters; absence here means 'not reported in the supplied text', not 'not measured'"],
        "undetermined": [],
    })

    # ---- Q3: how two objects are connected ----
    methods = [n for n in nodes if n.get("type") == "method"]
    anchors = [n for n in nodes if n.get("type") in {"dataset", "metric"}]
    methods.sort(key=lambda n: (-n.get("occurrences", 0), n["id"]))
    anchors.sort(key=lambda n: (-n.get("occurrences", 0), n["id"]))
    adj = _adjacency(edges)
    q3_rows: list[dict] = []
    q3_undetermined: list[dict] = []
    q3_pair: tuple[dict, dict] | None = None
    for start in methods[:3]:
        for goal in anchors[:3]:
            if start["id"] == goal["id"]:
                continue
            path = _shortest_path(adj, start["id"], goal["id"], max_hops=3)
            if not path:
                continue
            q3_pair = (start, goal)
            q3_rows.append({
                "subject": start["id"], "object": goal["id"],
                "subject_name": start["name"], "object_name": goal["name"],
                "path_nodes": [start["id"]] + [e["object"] if e["subject"] == start["id"] else e["subject"] for e in path],
                "edges": [{"id": e["id"], "type": e["type"], "subject": e["subject"], "object": e["object"],
                           "stance": e.get("stance"), "evidence_strength": e.get("evidence_strength"),
                           "conditions": e.get("conditions", [])[:2],
                           "evidence": e.get("evidence", [])[:2]} for e in path],
                "hops": len(path),
            })
            break
        if q3_rows:
            break
    if not q3_rows and methods and anchors:
        start, goal = methods[0], anchors[0]
        co = len([c for c in graph.get("candidates") or []
                  if {c.get("subject"), c.get("object")} & {start["id"], goal["id"]}])
        q3_undetermined.append({
            "subject": start["id"], "object": goal["id"],
            "subject_name": start["name"], "object_name": goal["name"],
            "reason": "no explicit relation path up to 3 hops among the top-3 method/anchor pairs",
            "co_mention_candidates": co,
            "note": "co-occurrence without an explicit relation verb is not evidence; recorded as undetermined",
        })
    q3_evidence = [{"edge": e["id"], **ev} for row in q3_rows for e in row["edges"] for ev in (e.get("evidence") or [])[:1]]
    results.append({
        "id": "Q3",
        "question": "How is the most-mentioned method connected to the most-mentioned dataset/metric?",
        "question_zh": "最常出现的方法与最常出现的数据集/指标之间是怎样连接的？",
        "source": "builtin",
        "executed": True,
        "method": "BFS shortest path up to 3 hops over explicit edges, top-3 method x top-3 anchor pairs",
        "status": "answered" if q3_rows else "no_result",
        "answer": (f"{q3_rows[0]['subject_name']} reaches {q3_rows[0]['object_name']} in "
                   f"{len(q3_rows[0]['edges'])} hop(s) via "
                   + " -> ".join(e["type"] for e in q3_rows[0]["edges"])) if q3_rows
                  else "no explicit relation path was found between the most-mentioned objects",
        "rows": q3_rows,
        "evidence": q3_evidence[:8],
        "subgraph": {"nodes": sorted({*([q3_rows[0]['subject'], q3_rows[0]['object']] if q3_rows else [])}),
                     "edges": [e["id"] for e in (q3_rows[0]["edges"] if q3_rows else [])]},
        "limitations": [] if q3_rows else [
            "edges require both endpoints as nodes plus an explicit verb pattern in one sentence",
            "pairs tried: " + ", ".join(f"{m['name']}<->{a['name']}" for m in methods[:3] for a in anchors[:3])],
        "undetermined": q3_undetermined,
    })

    # ---- Q4: inventory ----
    type_counts: dict[str, int] = {}
    for node in nodes:
        type_counts[node["type"]] = type_counts.get(node["type"], 0) + 1
    edge_counts: dict[str, int] = {}
    for edge in edges:
        edge_counts[edge["type"]] = edge_counts.get(edge["type"], 0) + 1
    inventory = {
        "nodes": len(nodes), "edges": len(edges),
        "nodes_by_type": dict(sorted(type_counts.items())),
        "edges_by_type": dict(sorted(edge_counts.items())),
        "nodes_in_both_papers": len(shared),
        "evidence_records": sum(len(n.get("evidence") or []) for n in nodes) + sum(len(e.get("evidence") or []) for e in edges),
        "conflicts": len(graph.get("conflicts") or []),
        "candidate_merges": len(graph.get("candidate_merges") or []),
        "co_mention_candidates": len(graph.get("candidates") or []),
    }
    results.append({
        "id": "Q4",
        "question": "What does the built graph contain, per paper and per type?",
        "question_zh": "构建出的图谱包含什么（按论文、按类型）？",
        "source": "builtin",
        "executed": True,
        "method": "count over nodes, edges, evidence records",
        "status": "answered",
        "answer": (f"{inventory['nodes']} nodes, {inventory['edges']} edges, "
                   f"{inventory['nodes_in_both_papers']} shared by both papers"),
        "rows": [inventory],
        "subgraph": {"nodes": [], "edges": []},
        "limitations": [],
        "undetermined": [],
    })

    # ---- case-declared questions ----
    for i, question in enumerate(questions, start=1):
        results.append(_answer_question(question, i, nodes, edges, node_by_id, per_metric, adj, graph))
    return results


def _answer_question(question: str, index: int, nodes: list[dict], edges: list[dict],
                     node_by_id: dict[str, dict], per_metric: dict[str, list[dict]],
                     adj: dict, graph: dict) -> dict:
    low = question.lower()
    matches = _match_nodes(question, nodes)
    matched_ids = [m[0]["id"] for m in matches]
    base = {
        "id": f"QC{index}",
        "question": question,
        "source": "case",
        "executed": True,
        "matched_nodes": matched_ids,
    }

    def result(status: str, method: str, answer: str, rows: list, evidence: list | None = None,
               limitations: list | None = None, undetermined: list | None = None) -> dict:
        payload = dict(base)
        payload.update({
            "method": method, "status": status, "answer": answer, "rows": rows,
            "evidence": evidence or [], "subgraph": {"nodes": sorted({*matched_ids})},
            "limitations": limitations or [], "undetermined": undetermined or [],
        })
        return payload

    if re.search(r"conflict|disagree|inconsisten|contradict", low):
        conflicts = graph.get("conflicts") or []
        if not conflicts:
            return result("no_result", "list recorded conflicts",
                          "no conflict between the two papers was recorded",
                          [], limitations=["absence of a recorded conflict is not proof of agreement"])
        return result("answered", "list recorded conflicts", f"{len(conflicts)} conflict(s) recorded",
                      conflicts[:6])

    if re.search(r"shared|common|both papers|across (the )?papers|cross-paper", low):
        shared = [n for n in nodes if len(n.get("sources") or []) >= 2]
        if not shared:
            return result("no_result", "list cross-paper merged nodes", "no shared object found", [],
                          limitations=["merging needs an explicit alias/expansion basis"])
        return result("answered", "list cross-paper merged nodes",
                      f"{len(shared)} object(s) appear in both papers",
                      [{"node": n["id"], "name": n["name"], "type": n["type"],
                        "basis": sorted({b.get("basis", "") for b in n.get("merge_basis") or []})}
                       for n in shared[:10]])

    if re.search(r"how many|how much|count|number of", low):
        return result("answered", "count over the graph",
                      f"{len(nodes)} nodes and {len(edges)} edges", [{
                          "nodes": len(nodes), "edges": len(edges),
                          "by_type": {t: sum(1 for n in nodes if n["type"] == t)
                                      for t in sorted({n["type"] for n in nodes})}}])

    if re.search(r"value|score|performance|result|accuracy|metric", low):
        rows = []
        for nid in matched_ids:
            for obs in per_metric.get(nid, [])[:4]:
                rows.append({"metric": node_by_id[nid]["name"], "value": obs["value_raw"],
                             "source_id": obs["source_id"], "paragraph_id": obs["paragraph_id"],
                             "locator": obs["locator"], "quote": (obs["quote"] or "")[:220]})
        if rows:
            return result("answered", "metric observations for matched metric nodes",
                          f"{len(rows)} value(s) found", rows)
        metric_any = [n for n in nodes if n.get("type") == "metric"][:5]
        return result("no_result", "metric observations for matched metric nodes",
                      "no numeric value could be bound to the matched metric in the supplied text",
                      [{"available_metrics": [n["name"] for n in metric_any]}],
                      limitations=["values are only bound when metric and number share a sentence"])

    if re.search(r"relation|link|connect|associated|path|between", low) and len(matched_ids) >= 2:
        path = _shortest_path(adj, matched_ids[0], matched_ids[1], max_hops=3)
        if path:
            return result("answered", "shortest path over explicit edges",
                          f"{len(path)} hop(s)", [{"edges": path}],
                          evidence=[e.get("evidence", [])[:1] for e in path])
        co = len(graph.get("candidates") or [])
        return result("no_result", "shortest path over explicit edges",
                      "no explicit relation path was found", [],
                      undetermined=[{"pair": matched_ids[:2], "reason": "no explicit edge up to 3 hops",
                                     "co_mention_candidates_in_graph": co}])

    if matched_ids:
        node = node_by_id[matched_ids[0]]
        related = [e for e in edges if node["id"] in (e["subject"], e["object"])][:8]
        return result("answered", "entity card: node plus its explicit edges",
                      f"{node['name']} ({node['type']}) with {len(related)} explicit edge(s)",
                      [{"node": node["id"], "name": node["name"], "type": node["type"],
                        "aliases": node.get("aliases"), "sources": node.get("sources"),
                        "edges": [{"id": e["id"], "type": e["type"], "subject": e["subject"],
                                   "object": e["object"], "evidence": e.get("evidence", [])[:1]}
                                  for e in related]}],
                      evidence=_evidence_of(node, 3))

    return result("no_result", "entity match against node names and aliases",
                  "the question names no object present in the graph",
                  [{"searched_nodes": len(nodes), "example_names": [n["name"] for n in nodes[:6]]}],
                  limitations=["a paraphrased object that never appears verbatim in the text cannot be matched"])
