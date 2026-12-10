"""contract.py — anchor verification and the dynamic output_contract binder.

Anchors: a quote is kept only if it is found verbatim (normalised) at its
`p<page>:b<block>` locator, or in a forward span of at most three blocks on the same
page. Contract: five plausible `output_contract` shapes are normalised and contract
fields are matched to note views by name then description; unmapped fields become null
with a degradation and the result is `partial` (never silently empty).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .reader import norm_space, match_norm, parse_locator, now_iso


"""Anchor verification: every claim must quote text that really exists at its locator.

A locator is `p<page>:b<block>` (1-based page, 1-based block within that page in
reading order).  Verification normalises both sides (ligatures, NFKC, dash and
quote variants, whitespace) and then looks for the quote inside the block text.

A quote may legitimately span a block boundary: a sentence that starts at the
end of one paragraph block and continues in the next.  Spanning is accepted only
forward within the same page (at most two following blocks), and the match mode
is recorded, so a reviewer can see exactly what was checked.  Nothing is ever
"close enough": no fuzzy matching, no edit distance, no invented page numbers.
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple


MAX_SPAN = 3
ELLIPSIS_RE = re.compile(r"\s*(?:\.\.\.|\u2026)\s*")
MIN_FRAGMENT = 6


def norm(text: Any) -> str:
    return match_norm(text if isinstance(text, str) else "")


def block_index(payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for block in payload.get("blocks") or []:
        loc = block.get("locator")
        if loc:
            out[loc] = block
    return out


def _fragments(quote: str) -> List[str]:
    parts = [p for p in ELLIPSIS_RE.split(quote) if norm(p)]
    if len(parts) <= 1:
        return [quote]
    return [p for p in parts if len(norm(p)) >= MIN_FRAGMENT]


def _span_text(loc: str, blocks: Dict[str, Dict[str, Any]], span: int) -> Optional[Tuple[str, List[str]]]:
    parsed = parse_locator(loc)
    if not parsed:
        return None
    page = parsed["page"]
    texts: List[str] = []
    used: List[str] = []
    for offset in range(span):
        cur = "p%d:b%d" % (page, parsed["block"] + offset)
        block = blocks.get(cur)
        if block is None:
            break
        texts.append(block.get("text") or "")
        used.append(cur)
    if not texts:
        return None
    return ("\n".join(texts), used)


def check_quote(quote: Any, locator: Any, blocks: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "locator": locator if isinstance(locator, str) else "",
        "quote": quote if isinstance(quote, str) else "",
        "ok": False,
        "match": "fail",
        "checked_locators": [],
        "why": "",
    }
    if not isinstance(quote, str) or not quote.strip():
        rec["why"] = "empty quote"
        return rec
    if not isinstance(locator, str) or not parse_locator(locator):
        rec["why"] = "malformed or missing locator"
        return rec
    if locator not in blocks:
        rec["why"] = "locator does not exist in the parsed document"
        return rec
    fragments = _fragments(quote)
    if not fragments:
        rec["why"] = "quote is empty after ellipsis split"
        return rec
    for span in range(1, MAX_SPAN + 1):
        joined = _span_text(locator, blocks, span)
        if not joined:
            break
        haystack, used = joined
        if all(norm(frag) in norm(haystack) for frag in fragments):
            rec["ok"] = True
            rec["match"] = "block" if span == 1 else "span"
            rec["checked_locators"] = used
            return rec
    rec["why"] = "quote not found verbatim in the block (nor in a forward span)"
    return rec


def locate_quote(quote: Any, blocks: Dict[str, Dict[str, Any]], pages: Optional[Iterable[int]] = None) -> Optional[str]:
    if not isinstance(quote, str) or not quote.strip():
        return None
    allowed = set(pages) if pages is not None else None

    def sort_key(item: Tuple[str, Dict[str, Any]]) -> Tuple[int, int]:
        parsed = parse_locator(item[0]) or {}
        return (int(parsed.get("page") or 0), int(parsed.get("block") or 0))

    for loc, _block in sorted(blocks.items(), key=sort_key):
        parsed = parse_locator(loc) or {}
        if allowed is not None and parsed.get("page") not in allowed:
            continue
        rec = check_quote(quote, loc, blocks)
        if rec["ok"]:
            return loc
    return None


def verify_all(evidence: Iterable[Dict[str, Any]], blocks: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    records: List[Dict[str, Any]] = []
    for item in evidence:
        quote = item.get("quote") if isinstance(item, dict) else None
        loc = item.get("locator") if isinstance(item, dict) else None
        rec = check_quote(quote, loc, blocks)
        if isinstance(item, dict) and item.get("used_by"):
            rec["used_by"] = item["used_by"]
        records.append(rec)
    checked = len(records)
    ok = sum(1 for r in records if r["ok"])
    return {
        "checked": checked,
        "ok": ok,
        "failed": checked - ok,
        "hit_rate": round(ok / checked, 4) if checked else 1.0,
        "threshold": 0.98,
        "pass": (checked > 0 and ok == checked),
        "failures": [r for r in records if not r["ok"]][:40],
        "records": records,
    }

"""Unknown `output_contract` -> a result.json shaped exactly like the contract.

The platform decides the contract at run time, so nothing here is hardcoded to
one field list.  Five plausible shapes are normalised (a bare list, a
`fields` list, a JSON-Schema with `properties`/`required`, a `name -> spec`
mapping, or no contract at all).  A contract name is matched to a canonical
note view by name first, then by description; unmatched names become `null`
plus a recorded degradation instead of an invented value.

`submission_meta` holds everything the contract does not name: case id, status,
sources, degradations, coverage, anchor verification and the contract shape that
was seen -- so a reviewer can tell how the result was produced and where it
degrades.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple


META_KEY = "submission_meta"
STATUSES = ("complete", "partial", "failed")
SCALAR_TYPES = {"string", "number", "integer", "boolean", "array", "object"}

SYNONYMS: Dict[str, List[str]] = {
    "case_id": ["case_id", "caseid", "case id", "case_identifier", "案例编号"],
    "status": ["status", "run_status", "completion_status", "state", "运行状态"],
    "uncertainties": ["uncertainties", "uncertainty", "open_questions", "unknowns", "ambiguities",
                      "unclear_items", "caveats", "不确定项"],
    "degradations": ["degradations", "degradation", "limitations_of_run", "known_issues"],
    "card": ["paper_card", "papercard", "card", "structured_notes", "paper_notes", "report_card",
             "note_fields", "fields_summary", "论文卡片", "结构化笔记"],
    "sections": ["section_notes", "section_summaries", "sections", "chapter_notes", "sections_outline",
                 "outline", "section_breakdown", "章节笔记", "章节总结"],
    "knowledge_items": ["knowledge_items", "knowledge_base", "knowledge", "concepts", "glossary",
                        "key_terms", "terms", "entities", "knowledge_points", "knowledge_items_list",
                        "知识点", "术语表"],
    "evidence": ["evidence", "evidence_list", "sources", "source_evidence", "anchors", "citations",
                 "evidence_links", "quotes", "locators", "证据"],
    "coverage": ["coverage", "coverage_report", "stats", "statistics", "counts", "summary_counts"],
    "summary": ["summary", "one_line_summary", "overview", "synopsis", "gist", "tldr", "tl_dr",
                "abstract_summary", "摘要", "总结"],
    "title": ["title", "paper_title", "document_title", "标题"],
    "authors": ["authors", "author_list", "byline", "作者"],
    "year": ["year", "publication_year", "pub_year", "年份"],
    "venue": ["venue", "journal", "conference", "publisher", "期刊", "会议"],
    "language": ["language", "lang", "语言"],
    "n_pages": ["n_pages", "page_count", "num_pages", "pages", "页数"],
    "research_question": ["research_question", "research_questions", "question", "problem",
                          "objective", "aim", "goal", "研究问题"],
    "data": ["data", "datasets", "dataset", "data_used", "data_sources", "materials", "数据"],
    "method": ["method", "methods", "methodology", "approach", "方法", "研究方法"],
    "findings": ["findings", "main_findings", "key_findings", "results_main", "result", "发现", "主要发现"],
    "conclusions": ["conclusions", "conclusion", "takeaways", "concluding_remarks", "结论"],
    "limitations": ["limitations", "limitation", "constraints", "局限", "研究局限"],
    "notes_markdown": ["notes_markdown", "markdown", "notes_text", "note_markdown", "report_markdown",
                       "notes", "笔记"],
    "questions": ["questions", "qa", "answers", "questions_and_answers", "问答"],
    "references": ["references", "bibliography", "reference_list", "参考文献"],
    "documents": ["documents", "files", "source_files", "materials_used"],
    "index": ["index", "search_index", "检索索引"],
}

PROP_ALIASES: Dict[str, List[str]] = {
    "heading": ["heading", "title", "section", "name"],
    "title": ["title", "heading", "name"],
    "level": ["level"],
    "number": ["number"],
    "locator": ["locator", "anchor", "location", "source_locator", "loc"],
    "quote": ["quote", "text", "snippet", "verbatim", "excerpt", "evidence_text"],
    "text": ["text", "quote", "value", "content", "sentence"],
    "summary": ["summary", "purpose", "gist", "sentence"],
    "purpose": ["purpose", "summary"],
    "status": ["status", "note_status"],
    "page": ["page"],
    "role": ["role"],
    "id": ["id", "term", "canonical"],
    "evidence": ["evidence", "sources", "anchors", "citations", "locators"],
    "key_points": ["key_points", "points", "key_points_list"],
    "term": ["term", "canonical", "name"],
    "definition": ["definition", "description", "text"],
    "kind": ["kind", "type", "category"],
    "aliases": ["aliases", "synonyms"],
    "value": ["value", "size"],
    "size": ["size", "value"],
    "name": ["name", "term", "title", "heading"],
    "authors": ["authors"],
    "year": ["year"],
    "confidence": ["confidence"],
    "used_by": ["used_by"],
}

GENERIC_SYNONYMS = {
    "id", "status", "data", "name", "title", "year", "page", "pages", "type", "value",
    "text", "notes", "markdown", "state", "case id", "card", "terms",
}


def _norm_words(text: str) -> List[str]:
    return [w for w in re.split(r"[^0-9a-z\u4e00-\u9fff]+", (text or "").lower()) if w]


def _synonym_pairs():
    for canonical, names in SYNONYMS.items():
        for name in names:
            yield canonical, name, _norm_words(name)


_SYN_PAIRS = sorted(list(_synonym_pairs()), key=lambda row: (-len(row[1]), row[1]))


def match_canonical(name: str, description: str = "") -> Optional[str]:
    words = _norm_words(name)
    if not words:
        words = _norm_words(description)
        if not words:
            return None
        joined = " ".join(words)
        for canonical, syn, syn_words in _SYN_PAIRS:
            if not syn_words or syn in GENERIC_SYNONYMS:
                continue
            if " " + " ".join(syn_words) + " " in " " + joined + " ":
                return canonical
        return None
    joined = " ".join(words)
    for canonical, syn, syn_words in _SYN_PAIRS:
        if syn_words and syn_words == words:
            return canonical
    for canonical, syn, syn_words in _SYN_PAIRS:
        if not syn_words:
            continue
        needle = " " + " ".join(syn_words) + " "
        if needle in " " + joined + " ":
            return canonical
    if description:
        joined_desc = " ".join(_norm_words(description))
        for canonical, syn, syn_words in _SYN_PAIRS:
            if not syn_words or syn in GENERIC_SYNONYMS:
                continue
            if " " + " ".join(syn_words) + " " in " " + joined_desc + " ":
                return canonical
    return None


def match_property(prop: str) -> Optional[str]:
    words = _norm_words(prop)
    if not words:
        return None
    joined = " ".join(words)
    for canonical, aliases in PROP_ALIASES.items():
        if canonical in words:
            return canonical
    for canonical, aliases in PROP_ALIASES.items():
        for alias in aliases:
            if " " + alias.replace("_", " ") + " " in " " + joined + " ":
                return canonical
    return match_canonical(prop)


@dataclass
class FieldSpec:
    path: str
    name: str
    type: str = "unknown"
    required: bool = True
    description: str = ""
    schema: Any = None


@dataclass
class Contract:
    fields: List[FieldSpec] = field(default_factory=list)
    shape: str = "absent"
    warnings: List[str] = field(default_factory=list)
    raw: Any = None


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _spec_from_node(name: str, node: Any, path: str, required: bool, out: List[FieldSpec]) -> None:
    if isinstance(node, str) and node.lower() in SCALAR_TYPES:
        out.append(FieldSpec(path=path, name=name, type=node.lower(), required=required, schema=None))
        return
    if isinstance(node, list):
        out.append(FieldSpec(path=path, name=name, type="array", required=required, schema=node))
        return
    if not isinstance(node, dict):
        out.append(FieldSpec(path=path, name=name, type="unknown", required=required))
        return
    declared = str(node.get("type") or "").lower()
    if not declared:
        if isinstance(node.get("properties"), dict):
            declared = "object"
        elif isinstance(node.get("items"), (dict, list)):
            declared = "array"
    out.append(
        FieldSpec(
            path=path,
            name=name,
            type=declared or "unknown",
            required=required,
            description=str(node.get("description") or node.get("desc") or ""),
            schema=node,
        )
    )


def normalize_contract(case: Dict[str, Any]) -> Contract:
    contract = Contract()
    raw = None
    for key in ("output_contract", "outputContract", "expected_outputs", "outputs", "result_contract"):
        if isinstance(case.get(key), (dict, list)):
            raw = case[key]
            contract.raw = raw
            break
    if raw is None:
        contract.shape = "absent"
        contract.warnings.append("no output_contract in case.json; the default note schema is emitted")
        return contract

    required_names: List[str] = []
    if isinstance(raw, list):
        contract.shape = "list"
        _read_field_list(raw, required_names, contract)
    elif isinstance(raw, dict):
        if isinstance(raw.get("fields"), list):
            contract.shape = "dict-with-fields"
            required_names = [str(n) for n in (raw.get("required") or [])]
            _read_field_list(raw["fields"], required_names, contract)
        elif isinstance(raw.get("properties"), dict):
            contract.shape = "json-schema"
            required_names = [str(n) for n in (raw.get("required") or [])]
            for name, node in raw["properties"].items():
                _spec_from_node(name, node, name, name in required_names or not required_names, contract.fields)
        elif isinstance(raw.get("output_contract"), (dict, list)):
            contract.shape = "wrapped"
            inner = normalize_contract({"output_contract": raw["output_contract"]})
            contract.fields = inner.fields
            contract.warnings.extend(inner.warnings)
        else:
            contract.shape = "dict-name-spec"
            for name, node in raw.items():
                if name in {"instructions", "notes", "description", "version", "_comment"}:
                    continue
                _spec_from_node(name, node, name, True, contract.fields)
    if not contract.fields:
        contract.warnings.append("contract present (%s) but no field could be normalised" % contract.shape)
    return contract


def _read_field_list(items: Iterable[Any], required_names: List[str], contract: Contract) -> None:
    for item in items:
        if isinstance(item, str):
            contract.fields.append(FieldSpec(path=item, name=item, required=True))
            continue
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("field") or item.get("key") or item.get("id")
        if not name:
            continue
        name = str(name)
        node = item.get("schema") if isinstance(item.get("schema"), dict) else item
        required = bool(item.get("required", name in required_names or not required_names))
        _spec_from_node(name, node, name, required, contract.fields)


def build_views(notes: Dict[str, Any], case: Dict[str, Any]) -> Dict[str, Any]:
    card = notes.get("card") or {}
    views: Dict[str, Any] = {
        "case_id": notes.get("case_id") or "",
        "status": notes.get("status") or "partial",
        "uncertainties": notes.get("uncertainties") or [],
        "degradations": notes.get("degradations") or [],
        "card": card,
        "sections": notes.get("sections") or [],
        "knowledge_items": notes.get("knowledge_items") or [],
        "evidence": notes.get("evidence") or [],
        "coverage": notes.get("coverage") or {},
        "title": card.get("title") or "",
        "authors": card.get("authors") or [],
        "year": card.get("year") or "",
        "venue": card.get("venue") or "",
        "language": card.get("language") or "",
        "n_pages": card.get("n_pages") or 0,
        "research_question": card.get("research_question") or {},
        "data": card.get("data") or {},
        "method": card.get("method") or {},
        "findings": card.get("findings") or {},
        "conclusions": card.get("conclusions") or {},
        "limitations": card.get("limitations") or {},
        "notes_markdown": notes.get("notes_markdown") or "",
        "questions": notes.get("questions") or [],
        "references": notes.get("references") or {},
        "documents": notes.get("documents") or [],
        "index": notes.get("index") or {},
    }
    return views


def _default_result(views: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "case_id": views.get("case_id") or "",
        "status": views.get("status") or "partial",
        "paper_card": views.get("card") or {},
        "sections": views.get("sections") or [],
        "knowledge_items": views.get("knowledge_items") or [],
        "evidence": views.get("evidence") or [],
        "coverage": views.get("coverage") or {},
        "uncertainties": views.get("uncertainties") or [],
        "degradations": views.get("degradations") or [],
        "documents": views.get("documents") or [],
        "notes_markdown": views.get("notes_markdown") or "",
    }


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return item
    if isinstance(value, str):
        return {"text": value}
    return {}


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def _simple(value: Any, declared: Optional[str]) -> Any:
    if value is None:
        return None
    declared = (declared or "").lower()
    if declared == "string" or (not declared and isinstance(value, str)):
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        if isinstance(value, list):
            parts = []
            for item in value:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    for key in ("text", "quote", "summary", "definition", "term", "title"):
                        candidate = item.get(key)
                        if isinstance(candidate, str) and candidate.strip():
                            parts.append(candidate)
                            break
            return "; ".join(p for p in parts if p)
        if isinstance(value, dict):
            for key in ("text", "quote", "summary", "definition", "headline", "note", "value", "title", "heading"):
                candidate = value.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    return candidate
            if value.get("status") == "not_reported" or value.get("searched"):
                return "not reported"
            return ""
        return str(value)
    if declared in ("number", "integer"):
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return int(value) if declared == "integer" else value
        if isinstance(value, str):
            m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", value)
            if m:
                num = float(m.group(1))
                return int(num) if declared == "integer" and num.is_integer() else num
        return None
    if declared == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "1")
        return bool(value)
    if declared == "array":
        return _as_list(value)
    if declared == "object":
        return _as_dict(value)
    return value


def _lookup(source: Dict[str, Any], prop: str) -> Tuple[Any, bool]:
    if not source:
        return None, False
    if prop in source and source[prop] is not None:
        return source[prop], True
    canon = match_property(prop) or prop
    for key, value in source.items():
        if key == canon and value is not None:
            return value, True
    for key, value in source.items():
        if match_property(key) == canon and value is not None:
            return value, True
    words = set(_norm_words(prop))
    for key, value in source.items():
        if words and words == set(_norm_words(key)) and value is not None:
            return value, True
    return None, False


def conform(value: Any, schema: Any, path: str, degradations: List[Dict[str, Any]]) -> Any:
    if schema is None:
        return _simple(value, None)
    if not isinstance(schema, dict):
        if isinstance(schema, str):
            return _simple(value, schema)
        if isinstance(schema, list):
            return conform(value, {"type": "array", "items": schema[0] if schema else None}, path, degradations)
        return _simple(value, None)

    for combiner in ("oneOf", "anyOf", "allOf"):
        options = schema.get(combiner)
        if isinstance(options, list) and options:
            return conform(value, options[0], path, degradations)

    declared = str(schema.get("type") or "").lower()
    properties = schema.get("properties")
    if properties is None and isinstance(schema.get("fields"), dict):
        properties = schema["fields"]
    if isinstance(properties, dict) and properties:
        source = _as_dict(value)
        out: Dict[str, Any] = {}
        required = schema.get("required")
        required_names = set(required) if isinstance(required, list) else set()
        for prop_name, prop_schema in properties.items():
            raw, found = _lookup(source, prop_name)
            if not found:
                out[prop_name] = None
                if prop_name in required_names:
                    degradations.append(
                        {"field": "%s.%s" % (path, prop_name), "reason": "no source value for this declared property"}
                    )
                continue
            out[prop_name] = conform(raw, prop_schema, "%s.%s" % (path, prop_name), degradations)
        return out

    items = schema.get("items")
    if items is not None or declared == "array":
        source = _as_list(value)
        return [
            conform(item, items if isinstance(items, dict) else (items[0] if isinstance(items, list) and items else None),
                    "%s[%d]" % (path, index), degradations)
            for index, item in enumerate(source)
        ]

    return _simple(value, declared or None)


def build_result(
    case: Dict[str, Any],
    notes: Dict[str, Any],
    *,
    status_override: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    views = build_views(notes, case)
    contract = normalize_contract(case)
    degradations: List[Dict[str, Any]] = list(notes.get("degradations") or [])
    status = status_override or notes.get("status") or "partial"
    if status not in STATUSES:
        status = "partial"

    if not contract.fields:
        result = _default_result(views)
        result["status"] = status
        report = {
            "contract_shape": "absent",
            "fields": [],
            "n_fields": 0,
            "n_filled": 0,
            "unfilled": [],
            "contract_warnings": contract.warnings,
        }
    else:
        values: Dict[str, Any] = {}
        rows: List[Dict[str, Any]] = []
        for spec in contract.fields:
            canonical = match_canonical(spec.name, spec.description)
            found = True
            if canonical is None:
                raw, found = _lookup(views, spec.name)
                canonical = spec.name if found else None
            else:
                raw = views.get(canonical)
                found = raw is not None
            if not found or raw is None:
                values[spec.path] = None
                degradations.append(
                    {"field": spec.path, "reason": "no canonical note view matched this contract field"}
                )
                rows.append({"field": spec.path, "canonical": canonical or "", "filled": False})
                continue
            schema = spec.schema
            if schema is None and spec.type in SCALAR_TYPES:
                schema = {"type": spec.type}
            values[spec.path] = conform(raw, schema, spec.path, degradations)
            rows.append(
                {
                    "field": spec.path,
                    "canonical": canonical or "",
                    "filled": values[spec.path] is not None,
                    "type": _type_of(values[spec.path]),
                }
            )
        result = dict(values)
        if "case_id" not in result:
            result["case_id"] = views.get("case_id") or ""
        if status == "complete":
            null_fields = [spec.path for spec in contract.fields if values.get(spec.path) is None]
            base_count = len(notes.get("degradations") or [])
            if null_fields or len(degradations) > base_count:
                status = "partial"
                notes = dict(notes)
                notes["status_reason"] = (
                    "contract had %d unfilled field(s)%s; status downgraded from complete to partial"
                    % (len(null_fields), (" and %d contract-level degradation(s)" % (len(degradations) - base_count))
                       if len(degradations) > base_count else "")
                )
        result["status"] = status
        report = {
            "contract_shape": contract.shape,
            "fields": rows,
            "n_fields": len(contract.fields),
            "n_filled": sum(1 for r in rows if r.get("filled")),
            "unfilled": [r["field"] for r in rows if not r.get("filled")],
            "contract_warnings": contract.warnings,
        }

    meta = {
        "case_id": views.get("case_id") or "",
        "status": status,
        "status_reason": notes.get("status_reason") or "",
        "skill": "pa06-structured-reading-notes",
        "version": notes.get("version") or "",
        "sources": notes.get("documents") or [],
        "degradations": _dedupe_degradations(degradations),
        "coverage": views.get("coverage") or {},
        "anchor_check": notes.get("anchor_check") or {},
        "contract_shape": contract.shape,
        "contract_warnings": contract.warnings,
        "decisions": notes.get("decisions_report") or {},
        "run": notes.get("run") or {},
        "generated_at": now_iso(),
    }
    result[META_KEY] = meta
    return result, report


def _dedupe_degradations(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set = set()
    out: List[Dict[str, Any]] = []
    for item in items:
        key = (str(item.get("kind") or ""), str(item.get("field") or ""), str(item.get("reason") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(item))
    return out


def _iter_quote_pairs(node: Any, path: str = "") -> Iterable[Tuple[str, str, str]]:
    if isinstance(node, dict):
        locator = node.get("locator") if isinstance(node.get("locator"), str) else None
        quote = node.get("quote") if isinstance(node.get("quote"), str) else None
        if locator and quote:
            yield (path or "result", locator, quote)
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                yield from _iter_quote_pairs(value, "%s.%s" % (path, key) if path else str(key))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _iter_quote_pairs(item, "%s[%d]" % (path, index))


def validate_result(
    result: Dict[str, Any],
    case: Dict[str, Any],
    blocks: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    violations: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    if not isinstance(result, dict) or not result:
        return {
            "ok": False,
            "violations": [{"code": "result_missing", "detail": "result.json is missing or not an object"}],
            "warnings": [],
            "coverage": {},
            "anchors": {},
        }
    meta = result.get(META_KEY) or {}
    case_id = str(result.get("case_id") or meta.get("case_id") or "").strip()
    expected = str(case.get("case_id") or case.get("id") or "").strip()
    if not case_id:
        violations.append({"code": "missing_case_id", "detail": "result.json has no case_id"})
    elif expected and case_id != expected:
        violations.append({"code": "case_id_mismatch", "detail": "%r != %r" % (case_id, expected)})

    contract = normalize_contract(case)
    if contract.fields:
        missing = [spec.path for spec in contract.fields if spec.path not in result]
        for path in missing:
            violations.append({"code": "contract_field_absent", "detail": path})
        for spec in contract.fields:
            if spec.path not in result:
                continue
            value = result[spec.path]
            if value is None:
                if spec.required:
                    warnings.append({"code": "contract_field_null", "detail": spec.path})
                continue
            declared = spec.type
            actual = _type_of(value)
            if declared in SCALAR_TYPES and declared != actual:
                if not (declared == "number" and actual == "integer"):
                    violations.append(
                        {"code": "type_mismatch", "detail": "%s: declared %s, got %s" % (spec.path, declared, actual)}
                    )
        report_fields = (meta.get("contract_shape") or "")
        if not report_fields:
            warnings.append({"code": "contract_shape_unrecorded", "detail": "submission_meta.contract_shape is empty"})

    status = str(meta.get("status") or result.get("status") or "").strip()
    degradations = meta.get("degradations") or []
    if status not in STATUSES:
        violations.append({"code": "unknown_status", "detail": status or "(empty)"})
    if status == "complete" and any(item.get("severity") == "blocking" for item in degradations):
        violations.append({"code": "dishonest_status",
                           "detail": "status=complete but a blocking degradation is recorded"})
    if status == "complete":
        nulls = [spec.path for spec in contract.fields if result.get(spec.path) is None]
        if nulls:
            violations.append({"code": "complete_with_null_fields", "detail": ", ".join(nulls[:8])})

    locators_checked = 0
    pairs = list(_iter_quote_pairs(result))
    unique_pairs = []
    seen_pairs = set()
    for path, locator, quote in pairs:
        key = (locator, match_norm(quote))
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        unique_pairs.append((path, locator, quote))
    pairs = unique_pairs
    anchor_report = verify_all(
        [{"locator": loc, "quote": quote, "used_by": [path]} for path, loc, quote in pairs],
        blocks,
    )
    for failure in anchor_report.get("failures") or []:
        violations.append(
            {
                "code": "anchor_unverified",
                "detail": "%s at %s: %s" % (failure.get("why") or "", failure.get("locator"), (failure.get("quote") or "")[:80]),
            }
        )
    for record in anchor_report.get("records") or []:
        if not parse_locator(record.get("locator") or ""):
            violations.append({"code": "malformed_locator", "detail": str(record.get("locator"))})
        locators_checked += 1


    coverage = {
        "contract_fields": len(contract.fields),
        "contract_fields_non_null": sum(1 for spec in contract.fields if result.get(spec.path) is not None),
        "anchors_checked": anchor_report.get("checked") or 0,
        "anchors_ok": anchor_report.get("ok") or 0,
        "anchor_hit_rate": anchor_report.get("hit_rate"),
        "note_coverage": meta.get("coverage") or {},
        "degradations": len(degradations),
        "status": status,
    }
    return {
        "verification_scope": {
            "checks": ["contract field presence and type", "case_id matches the case",
                       "locator syntax and existence", "quote verbatim at its locator",
                       "status honesty (no blocking degradation with complete, no null required field)"],
            "not_checked": ["layout correctness: whether the parser attached the right text to the right block",
                            "semantic completeness or correctness of the notes",
                            "OCR of scanned pages", "table/figure extraction accuracy"],
            "note": "A passing result means every quote matches its own source block; it does not prove "
                    "that the block is the semantically right one."},
        "ok": not violations,
        "violations": violations,
        "warnings": warnings,
        "coverage": coverage,
        "anchors": {k: anchor_report.get(k) for k in ("checked", "ok", "failed", "hit_rate", "pass", "threshold")},
        "locators_checked": locators_checked,
    }
