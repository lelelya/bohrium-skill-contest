# -*- coding: utf-8 -*-
"""tlcontract — dynamic `output_contract` in, contract-shaped result out.

The platform decides the field names of `result.json` per case, and never published
the schema. This module accepts the shapes a contract plausibly arrives in, maps
each declared field onto one canonical payload of this skill, and records how every
field was filled. It never invents a field value: an unmappable field stays `null`
with a stated reason.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

META_KEY = "submission_meta"
_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MAP = os.path.join(_HERE, "contract_map.json")

TYPE_NAMES = {"string", "number", "integer", "boolean", "array", "object", "null"}


# --------------------------------------------------------------------------- #
# 1. normalise whatever shape the contract has
# --------------------------------------------------------------------------- #

@dataclass
class FieldSpec:
    path: str
    type: str = "unknown"
    required: bool = True
    description: str = ""
    children: List["FieldSpec"] = field(default_factory=list)


@dataclass
class Contract:
    fields: List[FieldSpec] = field(default_factory=list)
    raw_shape: str = "absent"
    warnings: List[str] = field(default_factory=list)

    def paths(self) -> List[str]:
        return [f.path for f in self.fields]


def _type_of_value(value: Any) -> str:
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
    return "unknown"


def _is_type_word(value: str) -> bool:
    return value.strip().lower() in TYPE_NAMES


def _walk_list_spec(items: Iterable[Any], prefix: str, out: List[FieldSpec]) -> None:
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
        declared = str(item.get("type") or "").lower()
        required = bool(item.get("required", True))
        description = str(item.get("description") or item.get("desc") or "")
        if isinstance(child, (list, dict)):
            child_list = child if isinstance(child, list) else _from_mapping(child)
            parent = FieldSpec(path=f"{prefix}{name}", type="object", required=required, description=description)
            _walk_list_spec(child_list, f"{prefix}{name}.", parent.children)
            out.append(parent)
            continue
        out.append(FieldSpec(path=f"{prefix}{name}", type=declared or "unknown",
                             required=required, description=description))


def _from_mapping(mapping: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Turn {name: type} or {name: spec} into the list form used above."""
    items: List[Dict[str, Any]] = []
    for key, value in mapping.items():
        if isinstance(value, str) and _is_type_word(value):
            items.append({"name": key, "type": value})
        elif isinstance(value, dict):
            spec = {"name": key}
            spec.update({k: v for k, v in value.items()
                         if k in {"type", "required", "description", "desc", "fields", "properties", "items"}})
            if "type" in spec:
                spec["type"] = str(spec["type"]).lower()
            items.append(spec)
        elif isinstance(value, list):
            items.append({"name": key, "type": "array"})
        else:
            items.append({"name": key, "type": _type_of_value(value)})
    return items


def normalize_contract(case: Dict[str, Any]) -> Contract:
    contract = Contract()
    raw = None
    for key in ("output_contract", "outputContract", "expected_outputs", "outputs", "output_schema"):
        value = case.get(key)
        if isinstance(value, (dict, list)):
            raw = value
            break
    if raw is None and isinstance(case.get("case"), dict):
        for key in ("output_contract", "outputs", "expected_outputs"):
            value = case["case"].get(key)
            if isinstance(value, (dict, list)):
                raw = value
                break
    if raw is None:
        contract.raw_shape = "absent"
        contract.warnings.append(
            "case.json carried no output_contract: the canonical records are written, "
            "field names cannot be matched"
        )
        return contract

    if isinstance(raw, list):
        contract.raw_shape = "list"
        _walk_list_spec(raw, "", contract.fields)
    elif isinstance(raw.get("fields"), list):
        contract.raw_shape = "dict-with-fields"
        _walk_list_spec(raw["fields"], "", contract.fields)
    elif isinstance(raw.get("properties"), dict):
        contract.raw_shape = "json-schema"
        required = set(raw.get("required") or [])
        specs = _from_mapping(raw["properties"])
        for spec in specs:
            if "required" not in spec:
                spec["required"] = spec["name"] in required
        _walk_list_spec(specs, "", contract.fields)
    else:
        contract.raw_shape = "dict-name-spec"
        _walk_list_spec(_from_mapping(raw), "", contract.fields)

    if not contract.fields:
        contract.warnings.append(f"contract present ({contract.raw_shape}) but no field could be normalised")
    return contract


def flatten(specs: List[FieldSpec], prefix: str = "") -> List[FieldSpec]:
    out: List[FieldSpec] = []
    for spec in specs:
        if spec.children:
            out.extend(flatten(spec.children, f"{spec.path}."))
        else:
            out.append(spec)
    return out


# --------------------------------------------------------------------------- #
# 2. canonical payloads
# --------------------------------------------------------------------------- #

CANONICAL_DEFAULTS: Dict[str, Any] = {
    "case_id": "",
    "status": "partial",
    "source": {},
    "scope": {},
    "bilingual": [],
    "paragraphs": [],
    "translations": [],
    "translation": "",
    "glossary": [],
    "terms": [],
    "term_count": 0,
    "verification": {},
    "checks": {},
    "summary": {},
    "method": {},
    "needs_review": [],
    "excluded": [],
    "evidence": [],
    "locators": [],
    "target_language": "",
    "source_language": "",
    "notes": [],
}

# canonical name -> extra names that mean the same payload
ALIASES: Dict[str, List[str]] = {
    "bilingual": ["bilingual", "bilingual_alignment", "bilingual_paragraphs", "alignment",
                  "aligned_paragraphs", "paragraph_pairs", "dual_language", "side_by_side",
                  "bilingual_pairs", "parallel_paragraphs", "parallel_text", "bilingual_blocks",
                  "aligned_pairs", "paragraph_alignment", "alignment_records", "paragraph_pairs_list",
                  "双语", "对照", "双语对照", "平行语料"],
    "paragraphs": ["paragraphs", "segments", "units", "blocks", "paras", "paragraph_list"],
    "translations": ["translations", "translated_paragraphs", "target_paragraphs",
                     "translation_result", "translated_segments", "translations_by_paragraph",
                     "paragraph_translations", "translated_blocks", "translation_items",
                     "translation_output", "translations_list", "segment_translations"],
    "translation": ["translation", "translated_text", "target_text", "translated_document",
                    "final_translation", "translation_text", "target_document", "译文", "翻译",
                    "中文译文", "译文全文"],
    "glossary": ["glossary", "terminology", "term_base", "termbase", "lexicon", "术语表", "术语",
                 "glossary_table", "terminology_table", "term_mapping", "term_pairs",
                 "glossary_terms", "术语对照表", "terms_table"],
    "terms": ["terms", "term_list", "glossary_entries", "term_records"],
    "verification": ["verification", "validation", "quality_report", "self_check", "check_report",
                     "qa_report", "核验", "校验", "质量检查", "quality_checks", "verification_report",
                     "validation_report", "self_check_report", "audit", "audit_report"],
    "checks": ["checks", "checklist", "assertions", "items", "check_items"],
    "summary": ["summary", "statistics", "stats", "coverage", "overview", "摘要", "统计",
                "run_summary", "translation_summary"],
    "method": ["method", "methodology", "approach", "process", "pipeline", "方法",
               "method_note", "approach_note", "translation_method"],
    "needs_review": ["needs_review", "review_items", "uncertainties", "uncertain", "open_questions",
                     "manual_review", "待确认", "待复核", "不确定", "review_notes", "manual_check",
                     "unresolved", "uncertain_items", "issues", "open_issues"],
    "excluded": ["excluded", "skipped", "not_translated", "out_of_scope", "排除", "未翻译"],
    "source": ["source", "material", "document", "input", "provenance", "来源", "材料",
               "source_document", "source_meta", "document_info", "material_info", "source_reference"],
    "scope": ["scope", "coverage_scope", "range", "范围", "translation_scope", "coverage_info"],
    "evidence": ["evidence", "citations", "locators_evidence", "证据", "evidence_list", "quotes"],
    "locators": ["locators", "anchors", "positions", "定位", "source_locators"],
    "status": ["status", "run_status", "结果状态", "状态", "completion_status"],
    "target_language": ["target_language", "target_lang", "target_language_name", "目标语言"],
    "source_language": ["source_language", "source_lang", "源语言"],
    "case_id": ["case_id", "caseid", "task_id", "案例", "案例编号"],
    "notes": ["notes", "remarks", "comments", "说明", "备注"],
    "term_count": ["term_count", "glossary_size", "n_terms", "术语数量"],
}

STOP_TOKENS = {"the", "of", "a", "an", "data", "result", "results", "output", "outputs",
               "list", "info", "information", "value", "values", "content", "field", "fields"}


def _load_alias_map(path: str = DEFAULT_MAP) -> Dict[str, str]:
    """synonym (normalised) -> canonical key; from contract_map.json when present."""
    mapping: Dict[str, str] = {}
    for canon, names in ALIASES.items():
        mapping[_norm_key(canon)] = canon
        for name in names:
            mapping[_norm_key(name)] = canon
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            extra = json.load(fh)
        if isinstance(extra, dict):
            for canon, names in extra.items():
                if canon in ALIASES and isinstance(names, list):
                    for name in names:
                        mapping[_norm_key(str(name))] = canon
    except (OSError, ValueError):
        pass
    return mapping


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(text).lower())


def _name_tokens(text: str) -> List[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text))
    toks = [t for t in re.split(r"[^A-Za-z0-9\u4e00-\u9fff]+", spaced.lower()) if t]
    return [t for t in toks if t not in STOP_TOKENS]


# --------------------------------------------------------------------------- #
# 3. mapping
# --------------------------------------------------------------------------- #

def _type_compatible(declared: str, value: Any) -> Tuple[bool, str]:
    if declared in ("", "unknown", "any"):
        return True, ""
    actual = _type_of_value(value)
    if declared == actual:
        return True, actual
    if declared == "number" and actual in ("number", "integer"):
        return True, actual
    if declared == "integer" and actual == "number" and float(value).is_integer():
        return True, actual
    if declared in ("array", "object") and actual == "null":
        return True, actual
    return False, actual


def map_contract(case: Dict[str, Any], canonical: Dict[str, Any],
                 map_path: str = DEFAULT_MAP) -> Dict[str, Any]:
    contract = normalize_contract(case)
    aliases = _load_alias_map(map_path)
    values: Dict[str, Any] = {}
    report: List[Dict[str, Any]] = []
    warnings: List[str] = list(contract.warnings)

    flat = flatten(contract.fields)
    by_norm = {_norm_key(key): key for key in canonical}

    for spec in flat:
        leaf = spec.path.split(".")[-1]
        value: Any = None
        how = "unfillable"
        target_key = ""

        candidates = [spec.path, leaf]
        for cand in candidates:
            if cand in canonical:
                target_key, how = cand, "exact-name"
                break
            norm = _norm_key(cand)
            if norm in by_norm:
                target_key, how = by_norm[norm], "normalised-name"
                break
            if norm in aliases:
                target_key, how = aliases[norm], "synonym"
                break
        if not target_key:
            toks = set(_name_tokens(leaf))
            best, best_score = "", 0.0
            for key in canonical:
                key_toks = set(_name_tokens(key))
                if not key_toks or not toks:
                    continue
                score = len(toks & key_toks) / max(len(toks), 1)
                if score > best_score:
                    best, best_score = key, score
            if best and best_score >= 0.5:
                target_key, how = best, f"token-overlap({best_score:.2f})"

        if target_key:
            value = canonical.get(target_key)
            if value is None or value == "":
                value = None
            elif spec.type == "string" and isinstance(value, (list, dict)):
                value = _stringify(target_key, value)
            elif spec.type in ("array", "object") and isinstance(value, str):
                value = None
            compatible, actual = _type_compatible(spec.type, value) if value is not None else (True, "null")
            if not compatible:
                warnings.append(
                    f"contract field {spec.path!r} declares {spec.type} but the mapped payload is {actual}; left null"
                )
                value = None
                how += f"+type-mismatch({actual})"
            if value is None:
                how += "+empty"

        values[spec.path] = value
        report.append({
            "field": spec.path,
            "declared_type": spec.type,
            "required": spec.required,
            "mapped_to": target_key,
            "how": how,
            "filled": value is not None,
        })

    if not flat:
        warnings.append("no contract field to map; canonical records are still written")

    return {
        "values": values,
        "report": report,
        "warnings": warnings,
        "shape": contract.raw_shape,
        "fields": [s.path for s in flat],
        "field_specs": [{"path": s.path, "type": s.type, "required": s.required,
                         "description": s.description} for s in flat],
    }


def _stringify(key: str, value: Any) -> str:
    """Turn a structured payload into the plain string a string-typed field wants."""
    if key in {"bilingual", "paragraphs", "translations"} and isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict) and item.get("target"):
                parts.append(str(item["target"]))
        return "\n\n".join(parts)
    if key == "summary" and isinstance(value, dict):
        return ("translated {t}/{n} in-scope blocks; glossary {g} term(s); "
                "review items {r}; source chars {s} -> target chars {q}").format(
            t=value.get("blocks_translated", 0), n=value.get("blocks_translatable", 0),
            g=value.get("glossary_terms", 0), r=value.get("review_items", 0),
            s=value.get("chars_source", 0), q=value.get("chars_target", 0))
    if isinstance(value, list):
        return "\n".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, indent=2)
    return str(value)


def set_path(root: Dict[str, Any], path: str, value: Any) -> None:
    """Write a dotted contract path into nested objects."""
    parts = path.split(".")
    node = root
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def build_contract_result(case: Dict[str, Any], canonical: Dict[str, Any],
                          meta: Dict[str, Any], map_path: str = DEFAULT_MAP) -> Dict[str, Any]:
    """result.json = contract fields (nested as declared) + case_id + submission_meta."""
    mapping = map_contract(case, canonical, map_path=map_path)
    result: Dict[str, Any] = {}
    for path, value in mapping["values"].items():
        set_path(result, path, value)
    if "case_id" not in result:
        result["case_id"] = str(case.get("case_id") or case.get("id") or meta.get("case_id") or "")
    meta = dict(meta)
    meta["contract_mapping"] = mapping["report"]
    meta["contract_shape"] = mapping["shape"]
    meta["contract_fields"] = mapping["fields"]
    meta["contract_warnings"] = mapping["warnings"]
    result[META_KEY] = meta
    return result


def contract_coverage(result: Dict[str, Any], case: Dict[str, Any]) -> Dict[str, Any]:
    """How many declared contract fields carry a non-null value."""
    contract = normalize_contract(case)
    flat = flatten(contract.fields)
    if not flat:
        return {"declared": 0, "filled": 0, "missing": [], "rate": None}
    missing = []
    for spec in flat:
        node: Any = result
        ok = True
        for part in spec.path.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                ok = False
                break
        if not ok or node is None or node == "":
            missing.append(spec.path)
    return {"declared": len(flat), "filled": len(flat) - len(missing),
            "missing": missing, "rate": round((len(flat) - len(missing)) / len(flat), 4)}
