# -*- coding: utf-8 -*-
"""contract — adapt an unknown `output_contract` instead of hardcoding field names.

Normalisation accepts every shape a platform case plausibly carries:
  list[str] | list[dict] | {"fields": [...]} | JSON Schema | {name: type} | absent

Filling is deliberately conservative: exact name -> synonym table -> nested leaf ->
token overlap. Anything that cannot be matched stays `null` and becomes a *delivery*
degradation (which forbids `status=complete`), never a guessed value.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

TYPE_WORDS = {"string", "number", "integer", "boolean", "array", "object", "null"}

# contract field name (normalised) -> canonical value key produced by kg.py
SYNONYMS: dict[str, str] = {
    # graph
    "knowledge_graph": "knowledge_graph", "kg": "knowledge_graph", "graph": "knowledge_graph",
    "knowledgegraph": "knowledge_graph", "graph_data": "knowledge_graph", "kg_data": "knowledge_graph",
    "knowledge_graph_json": "knowledge_graph",
    "nodes": "nodes", "entities": "nodes", "entity_list": "nodes", "node_list": "nodes",
    "entity": "nodes", "objects": "nodes", "vertices": "nodes",
    "edges": "edges", "relations": "edges", "relationships": "edges", "links": "edges",
    "triples": "edges", "edge_list": "edges", "relation_list": "edges",
    "schema": "schema", "graph_schema": "schema", "ontology": "schema", "entity_types": "entity_types",
    "relation_types": "relation_types",
    # evidence
    "evidence": "evidence", "evidence_records": "evidence", "citations": "evidence",
    "source_spans": "evidence", "quotes": "evidence", "groundings": "evidence",
    "provenance": "evidence", "provenance_records": "evidence", "evidence_list": "evidence",
    "spans": "evidence", "supporting_evidence": "evidence", "grounded_evidence": "evidence",
    "sources": "sources", "source": "sources", "source_metadata": "sources",
    "documents": "sources", "papers": "sources", "corpus": "sources", "materials": "sources",
    "paper_metadata": "sources", "papers_metadata": "sources", "document_metadata": "sources",
    "source_metadata_list": "sources", "paper_info": "sources", "provenance_metadata": "sources",
    "identifiers": "identifiers", "doi": "doi_list", "dois": "doi_list",
    # queries
    "queries": "queries", "query_results": "queries", "query": "queries",
    "answers": "queries", "questions_answered": "queries", "subgraph_queries": "queries",
    # alignment
    "merge_decisions": "merges", "merges": "merges", "alignment": "merges",
    "entity_alignment": "merges", "canonicalisation": "merges", "canonicalization": "merges",
    "alias_map": "merges", "aliases": "merges", "dedup": "merges", "deduplication": "merges",
    "conflicts": "conflicts", "disagreements": "conflicts", "contradictions": "conflicts",
    "same_name_conflicts": "conflicts", "conflict_list": "conflicts", "value_conflicts": "conflicts",
    "candidate_merges": "candidate_merges", "candidates": "candidate_relations",
    "candidate_relations": "candidate_relations", "unconfirmed_relations": "candidate_relations",
    # honesty
    "uncertainties": "uncertainties", "uncertainty": "uncertainties", "open_questions": "uncertainties",
    "not_reported": "material_gaps", "missing": "material_gaps", "gaps": "material_gaps",
    "material_gaps": "material_gaps", "limitations": "limitations",
    "degradations": "degradations", "warnings": "degradations",
    # status
    "status": "status", "run_status": "status", "completion_status": "status",
    "result_status": "status", "state": "status",
    "case_id": "case_id", "case": "case_id", "id": "case_id", "caseId": "case_id", "case_name": "case_id",
    "summary": "summary", "overview": "summary", "description": "summary", "abstract": "summary",
    "findings": "summary", "narrative": "summary",
    "stats": "stats", "statistics": "stats", "metrics": "stats", "counts": "stats",
    "topic": "topic", "research_topic": "topic", "theme": "topic",
    "delta": "delta", "changes": "delta", "change_log": "delta", "update_log": "delta",
    "incremental_update": "delta",
    "backend": "backend", "parser": "backend", "parser_backend": "backend",
    "methods": "method_list", "method_entities": "method_list",
    "metrics_entities": "metric_list", "datasets": "dataset_list", "dataset_entities": "dataset_list",
    "researchers": "researcher_list", "authors": "authors", "author_list": "authors",
    "title": "title", "paper_title": "title", "titles": "title",
    "year": "year", "pub_year": "year", "publication_year": "year",
    "topic_entities": "task_list", "tasks": "task_list", "conclusions": "conclusion_list",
    "notes": "notes", "comments": "notes", "run": "run", "log": "run",
}

CANONICAL_KEYS = sorted(set(SYNONYMS.values()))


@dataclass
class FieldSpec:
    path: str
    type: str = "unknown"
    required: bool = True
    description: str = ""


@dataclass
class Contract:
    fields: list[FieldSpec] = field(default_factory=list)
    raw_shape: str = "absent"
    warnings: list[str] = field(default_factory=list)
    additional_properties: bool = True
    raw: Any = None


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null"


def _walk_spec_list(items: list, prefix: str, out: list[FieldSpec]) -> None:
    for item in items:
        if isinstance(item, str):
            out.append(FieldSpec(path=f"{prefix}{item}"))
            continue
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("field") or item.get("key") or item.get("id")
        if not name:
            continue
        child = item.get("fields") or item.get("properties")
        if isinstance(child, (list, dict)):
            _walk_spec_list(child if isinstance(child, list) else _dict_specs(child),
                            f"{prefix}{name}.", out)
            continue
        out.append(FieldSpec(
            path=f"{prefix}{name}",
            type=str(item.get("type") or "unknown").lower(),
            required=bool(item.get("required", True)),
            description=str(item.get("description") or item.get("desc") or "")[:200],
        ))


def _dict_specs(mapping: dict) -> list[dict]:
    items: list[dict] = []
    for key, value in mapping.items():
        if isinstance(value, str) and value.lower() in TYPE_WORDS:
            items.append({"name": key, "type": value.lower()})
        elif isinstance(value, dict):
            spec = {"name": key}
            spec.update({k: v for k, v in value.items()
                         if k in {"type", "required", "description", "desc", "fields", "properties"}})
            if "type" in spec:
                spec["type"] = str(spec["type"]).lower()
            items.append(spec)
        elif isinstance(value, list):
            items.append({"name": key, "type": "array", "description": ""})
        else:
            items.append({"name": key, "type": _type_of(value)})
    return items


def normalize_contract(case: dict) -> Contract:
    contract = Contract()
    raw = None
    for key in ("output_contract", "outputContract", "outputs", "expected_outputs", "result_schema"):
        if isinstance(case.get(key), (dict, list)):
            raw = case[key]
            contract.raw = raw
            break
    if raw is None:
        contract.raw_shape = "absent"
        contract.warnings.append("no output_contract found; the canonical result keys are emitted instead")
        return contract

    if isinstance(raw, list):
        contract.raw_shape = "list"
        _walk_spec_list(raw, "", contract.fields)
    elif isinstance(raw.get("fields"), list):
        contract.raw_shape = "dict-with-fields"
        _walk_spec_list(raw["fields"], "", contract.fields)
        if raw.get("additionalProperties") is False:
            contract.additional_properties = False
    elif isinstance(raw.get("properties"), dict):
        contract.raw_shape = "json-schema"
        contract.additional_properties = raw.get("additionalProperties", True) is not False
        specs = _dict_specs(raw["properties"])
        required = set(raw.get("required") or [])
        for spec in specs:
            if "required" not in spec:
                spec["required"] = spec["name"] in required
        _walk_spec_list(specs, "", contract.fields)
    else:
        contract.raw_shape = "dict-name-spec"
        if raw.get("additionalProperties") is False:
            contract.additional_properties = False
        _walk_spec_list(_dict_specs(raw), "", contract.fields)

    if not contract.fields:
        contract.warnings.append(f"contract present ({contract.raw_shape}) but no field could be normalised")
    return contract


def _norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")


def resolve_key(path: str, values: dict) -> str | None:
    """Which canonical value key fills this contract field (or None)."""
    norm = _norm_name(path)
    if norm in SYNONYMS and SYNONYMS[norm] in values:
        return SYNONYMS[norm]
    leaf = _norm_name(path.split(".")[-1])
    if leaf in SYNONYMS and SYNONYMS[leaf] in values:
        return SYNONYMS[leaf]
    if norm in values:
        return norm
    if leaf in values:
        return leaf
    tokens = {t for t in norm.split("_") if t}
    best: tuple[int, str] | None = None
    for key in values:
        key_tokens = set(_norm_name(key).split("_"))
        overlap = len(tokens & key_tokens)
        if overlap and (best is None or overlap > best[0]):
            best = (overlap, key)
    if best and best[0] >= max(1, len(tokens) - 1):
        return best[1]
    return None


def _coerce(value: Any, declared: str) -> tuple[Any, str | None]:
    """Return (value_for_field, rejection_reason)."""
    if value is None:
        return None, None
    declared = (declared or "unknown").lower()
    actual = _type_of(value)
    if declared in {"", "unknown", "any"}:
        return value, None
    if declared == "string":
        if actual == "string":
            return value, None
        if actual in {"number", "boolean"}:
            return str(value), None
        if actual == "array" and all(isinstance(v, (str, int, float)) for v in value):
            return "; ".join(str(v) for v in value), None
        return None, f"declared string but the canonical value is {actual}"
    if declared in {"number", "integer"}:
        if actual in {"number", "integer"}:
            return value, None
        if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value.strip()):
            return float(value) if declared == "number" else int(float(value)), None
        return None, f"declared {declared} but the canonical value is {actual}"
    if declared == "boolean":
        return (value, None) if actual == "boolean" else (None, f"declared boolean but got {actual}")
    if declared == "array":
        if actual == "array":
            return value, None
        if actual in {"string", "number", "boolean"}:
            return [value], None
        if actual == "object" and len(value) <= 20:
            return [value], None
        return None, f"declared array but the canonical value is {actual}"
    if declared == "object":
        return (value, None) if actual == "object" else (None, f"declared object but got {actual}")
    return value, None


def fill_contract(contract: Contract, values: dict) -> tuple[dict, list[dict], list[dict]]:
    """Return (fields_at_top_level, delivery_degradations, mapping_records)."""
    filled: dict[str, Any] = {}
    degradations: list[dict] = []
    mapping: list[dict] = []
    used: dict[str, list[str]] = {}
    for spec in contract.fields:
        key = resolve_key(spec.path, values)
        if key is None:
            filled[spec.path] = None
            degradations.append({"field": spec.path, "kind": "unfillable",
                                 "reason": "no canonical value matches this contract field name",
                                 "required": spec.required})
            mapping.append({"field": spec.path, "source_key": None, "how": "no_match"})
            continue
        value, rejection = _coerce(values.get(key), spec.type)
        if rejection:
            filled[spec.path] = None
            degradations.append({"field": spec.path, "kind": "type_mismatch", "reason": rejection,
                                 "source_key": key})
            mapping.append({"field": spec.path, "source_key": key, "how": "type_rejected"})
            continue
        filled[spec.path] = value
        mapping.append({"field": spec.path, "source_key": key, "how": "synonym" if _norm_name(spec.path) != key else "exact",
                        "declared_type": spec.type})
        used.setdefault(key, []).append(spec.path)
    return filled, degradations, mapping


def remaining_values(values: dict, mapping: list[dict]) -> dict:
    used = {m["source_key"] for m in mapping if m.get("source_key")}
    return {k: v for k, v in values.items() if k not in used}


def json_default(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)[:400]
