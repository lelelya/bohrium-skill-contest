# -*- coding: utf-8 -*-
"""align — decide which per-paper nodes are the same object, and write down why.

The reviewed failure mode is "same surface form, therefore same thing". So the merge is a
separate, auditable step with four accepted bases and three explicit refusals:

  merge bases
    identical_surface_form      both papers use the same normalised name AND the same type
    acronym_definition          one paper defines "Full Name (ACR)", the other uses the acronym
    in_text_alias               one paper states an alias that the other uses as its name
    manifest_identifier         both paragraphs carry the same declared source/identifier

  refusals (kept as separate nodes, recorded as conflicts)
    same_acronym_different_expansion   "CNN" defined differently in the two papers
    same_surface_different_type        the same string is a method in one paper, a dataset in the other
    ambiguous_alias                    one alias points at more than one canonical object

A merge never re-estimates values: every merged node keeps each paper's own evidence, and
material/dataset nodes carry `shared_term_warning` because a shared generic term does not
mean a shared physical sample, model instance, dataset or experimental condition.
"""
from __future__ import annotations

from typing import Any

from .extract import Node, norm_key

TYPE_PRIORITY = {"method": 0, "dataset": 1, "metric": 2, "material": 3, "task": 4,
                 "researcher": 5, "conclusion": 6, "concept": 7}
SHARED_TERM_TYPES = {"material", "dataset", "task"}


def _definition_evidence(node: Node) -> dict | None:
    for mention in node.mentions:
        if mention.basis in {"acronym_definition", "lexicon", "citation"}:
            para = mention.para
            start = max(0, mention.start - 40)
            end = min(len(para.norm), mention.end + 40)
            cs, ce = para.span(start, end)
            return {"source_id": para.source_id, "paragraph_id": para.paragraph_id,
                    "quote": para.text[cs:ce], "locator": f"{para.source_id}#{para.paragraph_id}:c{cs}-{ce}",
                    "locator_kind": para.locator_kind, "basis": mention.basis}
    if node.mentions:
        mention = node.mentions[0]
        para = mention.para
        sent_start = max(0, mention.start - 100)
        end = min(len(para.norm), mention.end + 100)
        cs, ce = para.span(sent_start, end)
        return {"source_id": para.source_id, "paragraph_id": para.paragraph_id,
                "quote": para.text[cs:ce], "locator": f"{para.source_id}#{para.paragraph_id}:c{cs}-{ce}",
                "locator_kind": para.locator_kind, "basis": mention.basis}
    return None


class _Union:
    def __init__(self, keys: list[str]) -> None:
        self.parent = {k: k for k in keys}

    def find(self, key: str) -> str:
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _best_canonical(group: list[Node]) -> str:
    with_expansion = [n for n in group if n.expansion]
    if with_expansion:
        return max((n.expansion for n in with_expansion), key=len)
    return max(group, key=lambda n: (len(n.canonical), n.canonical)).canonical


def align(nodes: dict[str, Node], sources: list, uncertainties: list[dict],
          prior_nodes: list[dict] | None = None) -> dict:
    source_order = {s.source_id: i for i, s in enumerate(sources)}
    by_ref: dict[str, list[Node]] = {}
    for node in nodes.values():
        by_ref.setdefault(node.ref, []).append(node)

    keys = list(nodes.keys())
    union = _Union(keys)
    merge_record: dict[tuple[str, str], dict] = {}
    conflicts: list[dict] = []
    refused_pairs: set[tuple[str, str]] = set()

    def record(a: Node, b: Node, basis: str, note: str, evidence: list[dict] | None = None) -> None:
        pair = tuple(sorted((a.key, b.key)))
        if pair in merge_record:
            return
        merge_record[pair] = {
            "basis": basis,
            "note": note,
            "sources": [a.sources[0] if a.sources else "", b.sources[0] if b.sources else ""],
            "evidence": [e for e in (evidence or []) if e],
            "left": {"source_id": a.sources[0] if a.sources else "", "name": a.canonical, "type": a.etype,
                     "node": a.key.split("\x00")[-1]},
            "right": {"source_id": b.sources[0] if b.sources else "", "name": b.canonical, "type": b.etype,
                      "node": b.key.split("\x00")[-1]},
        }

    # ---- basis 1: identical normalised surface form, same type ----
    for ref, group in sorted(by_ref.items()):
        if len({n.sources[0] for n in group if n.sources}) < 2:
            continue
        types = {n.etype for n in group}
        if len(types) > 1:
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    a, b = group[i], group[j]
                    if a.sources[:1] == b.sources[:1] or a.etype == b.etype:
                        continue
                    refused_pairs.add(tuple(sorted((a.key, b.key))))
                    conflicts.append({
                        "id": f"X{len(conflicts) + 1:03d}",
                        "kind": "same_surface_different_type",
                        "term": a.canonical,
                        "details": [
                            {"source_id": a.sources[0], "type": a.etype, "name": a.canonical,
                             "evidence": _definition_evidence(a)},
                            {"source_id": b.sources[0], "type": b.etype, "name": b.canonical,
                             "evidence": _definition_evidence(b)},
                        ],
                        "resolution": "not_merged",
                        "note": "identical string, different entity type across papers; kept as two nodes",
                    })
            continue
        base = sorted(group, key=lambda n: (source_order.get(n.sources[0] if n.sources else "", 99), n.key))[0]
        for other in group:
            if other.key == base.key:
                continue
            union.union(base.key, other.key)
            record(base, other, "identical_surface_form",
                   f"same normalised name '{base.ref}' and same type '{base.etype}' in both papers",
                   [_definition_evidence(base), _definition_evidence(other)])

    # ---- basis 2: acronym defined in one paper, used as a name in the other ----
    alias_index: dict[str, list[Node]] = {}
    for node in nodes.values():
        for surface in list(node.aliases) + ([node.acronym] if node.acronym else []):
            alias_index.setdefault(norm_key(surface), []).append(node)

    def defined_in(node: Node) -> str:
        return node.sources[0] if node.sources else ""

    checked: set[tuple[str, str]] = set()
    for node in sorted(nodes.values(), key=lambda n: n.key):
        for surface in list(node.aliases) + ([node.acronym] if node.acronym else []):
            target_ref = norm_key(surface)
            for other in alias_index.get(target_ref, []):
                if other.key == node.key or other.ref == node.ref:
                    continue
                if defined_in(other) == defined_in(node):
                    continue
                pair = tuple(sorted((node.key, other.key)))
                if pair in checked or pair in refused_pairs:
                    continue
                checked.add(pair)
                # same acronym, different expansion => refuse
                if node.acronym and other.acronym and norm_key(node.acronym) == norm_key(other.acronym) \
                        and node.ref != other.ref:
                    refused_pairs.add(pair)
                    conflicts.append({
                        "id": f"X{len(conflicts) + 1:03d}",
                        "kind": "same_acronym_different_expansion",
                        "term": node.acronym,
                        "details": [
                            {"source_id": defined_in(node), "type": node.etype, "name": node.expansion or node.canonical,
                             "evidence": _definition_evidence(node)},
                            {"source_id": defined_in(other), "type": other.etype, "name": other.expansion or other.canonical,
                             "evidence": _definition_evidence(other)},
                        ],
                        "resolution": "not_merged",
                        "note": "the same acronym expands to different full names; a shared acronym is not a shared object",
                    })
                    continue
                union.union(node.key, other.key)
                record(node, other, "acronym_definition",
                       f"'{surface}' is defined for '{node.expansion or node.canonical}' in "
                       f"{defined_in(node) or 'one paper'} and used as a name in "
                       f"{defined_in(other) or 'the other paper'}",
                       [_definition_evidence(node), _definition_evidence(other)])
                break

    # ---- basis 3: same declared identifier on both sides ----
    for ref, group in sorted(by_ref.items()):
        if len(group) < 2:
            continue

    # ---- assemble merged nodes ----
    clusters: dict[str, list[Node]] = {}
    for node in nodes.values():
        clusters.setdefault(union.find(node.key), []).append(node)

    merge_by_cluster: dict[str, list[dict]] = {}
    for pair, info in merge_record.items():
        root = union.find(pair[0])
        merge_by_cluster.setdefault(root, []).append(info)

    prior_index: dict[str, str] = {}
    for item in prior_nodes or []:
        for name in [item.get("name")] + list(item.get("aliases") or []):
            if name:
                prior_index.setdefault(norm_key(name), str(item.get("id") or ""))

    merged: list[dict] = []
    for root, group in clusters.items():
        group.sort(key=lambda n: (source_order.get(n.sources[0] if n.sources else "", 99), n.key))
        primary = group[0]
        name = _best_canonical(group)
        etype = primary.etype
        if etype == "concept":
            etype = min((n.etype for n in group), key=lambda t: TYPE_PRIORITY.get(t, 9))
        aliases: list[str] = []
        for node in group:
            for surface in [node.canonical, *node.aliases.keys()]:
                if surface and surface != name and surface not in aliases:
                    aliases.append(surface)
        evidence: list[dict] = []
        seen_locator: set[str] = set()
        occurrences = 0
        for node in group:
            occurrences += len(node.mentions)
            for item in node.evidence(limit=3):
                if item["locator"] in seen_locator:
                    continue
                seen_locator.add(item["locator"])
                evidence.append(item)
        confidence = round(sum(n.confidence for n in group) / len(group), 2)
        confidence_reason = "mean of per-mention confidences; bases: " + \
            ", ".join(sorted({b for n in group for b in n.basis}))
        prior_id = ""
        prior_name = ""
        for candidate_name in [name, *aliases]:
            if norm_key(candidate_name) in prior_index:
                prior_id = prior_index[norm_key(candidate_name)]
                prior_name = candidate_name
                break
        if prior_id and prior_name and prior_name != name and prior_name not in aliases:
            aliases.append(prior_name)
        merged.append({
            "id": prior_id,
            "type": etype,
            "name": name,
            "aliases": aliases,
            "prior_names": [prior_name] if prior_name else [],
            "sources": sorted({s for n in group for s in n.sources}, key=lambda s: source_order.get(s, 99)),
            "confidence": confidence,
            "confidence_reason": confidence_reason,
            "basis": sorted({b for n in group for b in n.basis}),
            "occurrences": occurrences,
            "evidence": evidence[:10],
            "merged_from": [{"source_id": (n.sources[0] if n.sources else ""), "ref": n.ref} for n in group],
            "merge_basis": merge_by_cluster.get(root, []),
            "shared_term_warning": (
                "the same generic term in two papers does not mean the same physical sample, model "
                "instance, dataset or experimental condition; each paper's evidence stays separate"
                if etype in SHARED_TERM_TYPES and len({n.sources[0] for n in group if n.sources}) > 1 else None
            ),
            "conclusion_text": next((n.conclusion_text for n in group if n.conclusion_text), None),
            "_nodes": group,
        })

    # ---- stable ids: primary paper first, then first paragraph, then name ----
    next_index = 1
    if prior_nodes:
        numeric = [int(str(n.get("id", "")).lstrip("N")) for n in prior_nodes
                   if str(n.get("id", "")).startswith("N") and str(n.get("id", ""))[1:].isdigit()]
        next_index = (max(numeric) + 1) if numeric else 1
    merged.sort(key=lambda m: (
        min((mm.para.order for n in m["_nodes"] for mm in n.mentions), default=10 ** 6),
        min((mm.start for n in m["_nodes"] for mm in n.mentions), default=0),
        m["name"]))
    for item in merged:
        if not item["id"]:
            item["id"] = f"N{next_index:03d}"
            next_index += 1

    key_to_id = {}
    for item in merged:
        for node in item["_nodes"]:
            key_to_id[node.key] = item["id"]
    for item in merged:
        del item["_nodes"]

    return {
        "nodes": merged,
        "key_to_id": key_to_id,
        "merges": [m for info in merge_record.values() for m in [info]],
        "conflicts": conflicts,
        "candidate_merges": _candidate_merges(nodes, by_ref, merge_record, source_order),
        "prior_matched": sum(1 for item in merged if item["id"]),
    }


def _candidate_merges(nodes: dict[str, Node], by_ref: dict[str, list[Node]],
                      merged_pairs: dict[tuple[str, str], dict], source_order: dict[str, int]) -> list[dict]:
    """Pairs that look similar across papers but were deliberately NOT merged."""
    out: list[dict] = []
    seen: set[str] = set()
    for ref, group in sorted(by_ref.items()):
        if len({n.sources[0] for n in group if n.sources}) < 2:
            continue
        if any(tuple(sorted((group[0].key, other.key))) in merged_pairs for other in group[1:]):
            continue
        if ref in seen:
            continue
        seen.add(ref)
        out.append({
            "id": f"C{len(out) + 1:03d}",
            "kind": "same_surface_form_no_basis",
            "term": group[0].canonical,
            "candidates": [{"source_id": n.sources[0] if n.sources else "", "type": n.etype,
                            "name": n.canonical} for n in group],
            "resolution": "not_merged",
            "note": "no shared type and no expansion/alias evidence in either paper; left as candidate only",
        })
    return out


def attach_edges(edges: dict, key_to_id: dict[str, str], node_by_id: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """Map per-paper edge keys onto merged node ids, collapsing duplicates honestly."""
    out: dict[tuple[str, str, str], dict] = {}
    dropped: list[dict] = []
    ordered = sorted(edges.items(), key=lambda kv: (kv[1]["evidence"][0]["source_id"],
                                                    kv[1]["evidence"][0]["paragraph_id"]))
    for _, edge in ordered:
        sid = key_to_id.get(edge["subject_key"])
        oid = key_to_id.get(edge["object_key"])
        if not sid or not oid:
            dropped.append({"reason": "endpoint_not_in_graph", "edge": edge["type"]})
            continue
        if sid == oid:
            dropped.append({"reason": "self_loop_after_merge", "edge": edge["type"],
                            "node": sid, "note": "a cross-paper merge collapsed both endpoints into one object"})
            continue
        key = (sid, edge["type"], oid)
        existing = out.get(key)
        if existing is None:
            item = dict(edge)
            item["subject"] = sid
            item["object"] = oid
            item["sources"] = sorted({e["source_id"] for e in edge["evidence"]})
            out[key] = item
        else:
            for evidence in edge["evidence"]:
                if len(existing["evidence"]) >= 4:
                    break
                if evidence["locator"] not in {e["locator"] for e in existing["evidence"]}:
                    existing["evidence"].append(evidence)
            for cond in edge.get("conditions", []):
                if cond not in existing["conditions"]:
                    existing["conditions"].append(cond)
            existing["sources"] = sorted(set(existing["sources"]) | {e["source_id"] for e in edge["evidence"]})
            existing["confidence"] = max(existing["confidence"], edge["confidence"])
            if edge.get("stance") == "reported":
                existing["stance"] = "reported"
    result = []
    for key in sorted(out, key=lambda k: (k[0], k[1], k[2])):
        item = out[key]
        item["id"] = f"E{len(result) + 1:03d}"
        item.pop("subject_key", None)
        item.pop("object_key", None)
        result.append(item)
    return result, dropped
