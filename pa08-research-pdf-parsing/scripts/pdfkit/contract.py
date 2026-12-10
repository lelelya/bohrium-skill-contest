# -*- coding: utf-8 -*-
"""Contract handling: normalize an unknown `output_contract`, map parsed
document data onto it, and verify the result against the source.

Design constraints (from the platform runtime contract):

* the contract is only known at run time and its shape is not documented, so
  normalization is tolerant and records the shape it saw;
* `result.json` must carry every contract field plus `case_id`;
* a field the skill cannot fill must be null and listed as a degradation, never
  invented; a `complete` status with degradations is a validation violation.

Adapted from the contest's `ckit` prototype (planning/prototype/ckit.py) and
extended with contract-driven value synthesis and source anchoring.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import qa as qa_engine
from . import util

META_KEY = "submission_meta"
LOCATOR_RE = util.LOCATOR_RE


# --------------------------------------------------------------------------- #
# contract normalization
# --------------------------------------------------------------------------- #


@dataclass
class Field:
    name: str
    type: str = "unknown"
    required: bool = True
    description: str = ""
    path: str = ""
    children: List["Field"] = field(default_factory=list)
    item_schema: Optional["Field"] = None

    def iter_children(self, prefix: str = "") -> Iterable["Field"]:
        for child in self.children:
            child.path = prefix + self.name + "." + child.name
            yield child
            for sub in child.iter_children(child.path + "."):
                yield sub


@dataclass
class Contract:
    fields: List[Field] = field(default_factory=list)
    raw_shape: str = "absent"
    warnings: List[str] = field(default_factory=list)
    raw: Any = None

    def required_paths(self) -> List[str]:
        out = []
        for f in self.fields:
            if f.required:
                out.append(f.name)
            for child in f.iter_children():
                if child.required:
                    out.append(child.path)
        return out

    def all_paths(self) -> List[str]:
        out = []
        for f in self.fields:
            out.append(f.name)
            for child in f.iter_children():
                out.append(child.path)
        return out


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
    return "unknown"


def normalize_contract(case: Dict[str, Any]) -> Contract:
    raw = None
    for key in ("output_contract", "outputContract", "outputs", "expected_outputs"):
        if isinstance(case.get(key), (dict, list)):
            raw = case[key]
            break
    contract = Contract(raw=raw)
    if raw is None:
        contract.raw_shape = "absent"
        contract.warnings.append(
            "no output_contract in case.json; emitting the canonical document result and recording the absence")
        return contract
    if isinstance(raw, list):
        contract.raw_shape = "list"
        contract.fields = [_field_from_spec(item) for item in raw if isinstance(item, (dict, str))]
        contract.fields = [f for f in contract.fields if f is not None]
    elif isinstance(raw, dict) and isinstance(raw.get("properties"), dict):
        contract.raw_shape = "json-schema"
        required = set(raw.get("required") or [])
        contract.fields = [_field_from_spec({"name": name, "required": name in required, **spec}
                                            if isinstance(spec, dict) else {"name": name, "type": str(spec)})
                           for name, spec in raw["properties"].items()]
    elif isinstance(raw, dict) and isinstance(raw.get("fields"), list):
        contract.raw_shape = "dict-with-fields"
        contract.fields = [_field_from_spec(item) for item in raw["fields"] if isinstance(item, (dict, str))]
    elif isinstance(raw, dict):
        contract.raw_shape = "dict-name-spec"
        contract.fields = [_field_from_spec({"name": name, **spec} if isinstance(spec, dict) else
                                            {"name": name, "type": str(spec) if isinstance(spec, str) else _type_of(spec)})
                           for name, spec in raw.items()]
    else:
        contract.raw_shape = "unsupported"
        contract.warnings.append("output_contract has an unsupported shape: %s" % type(raw).__name__)
    if not contract.fields:
        contract.warnings.append("output_contract present (%s) but no field could be normalized" % contract.raw_shape)
    return contract


def _field_from_spec(spec: Any) -> Optional[Field]:
    if isinstance(spec, str):
        return Field(name=spec)
    if not isinstance(spec, dict):
        return None
    name = spec.get("name") or spec.get("field") or spec.get("key") or spec.get("id")
    if not name:
        return None
    name = str(name)
    ftype = str(spec.get("type") or "").lower().strip()
    desc = str(spec.get("description") or spec.get("desc") or spec.get("instruction") or "")
    required = bool(spec.get("required", True))
    children: List[Field] = []
    props = spec.get("properties")
    if isinstance(props, dict):
        req = set(spec.get("required") or [])
        for child_name, child_spec in props.items():
            child = _field_from_spec({"name": child_name, "required": child_name in req,
                                      **(child_spec if isinstance(child_spec, dict) else {"type": str(child_spec)})})
            if child is not None:
                children.append(child)
    elif isinstance(spec.get("fields"), list):
        for child_spec in spec["fields"]:
            child = _field_from_spec(child_spec)
            if child is not None:
                children.append(child)
    item_schema = None
    items = spec.get("items")
    if isinstance(items, dict):
        item_schema = _field_from_spec({"name": "items", **items})
        if item_schema is not None:
            item_schema.name = "items"
            item_schema.path = name + "[]"
    if not ftype:
        if children:
            ftype = "object"
        elif item_schema is not None:
            ftype = "array"
        elif isinstance(spec.get("default"), list):
            ftype = "array"
        elif isinstance(spec.get("default"), dict):
            ftype = "object"
        elif isinstance(spec.get("default"), str):
            ftype = "string"
        else:
            ftype = "unknown"
    f = Field(name=name, type=ftype, required=required, description=desc,
              children=children, item_schema=item_schema)
    return f


# --------------------------------------------------------------------------- #
# synthesis
# --------------------------------------------------------------------------- #

_SYNONYMS = [
    (("caseid", "inputid", "sampleid", "materialid"), "case_id"),
    (("title", "papertitle", "documenttitle", "articletitle", "name"), "title"),
    (("authors", "author", "creators", "byline", "authornames"), "authors"),
    (("affiliations", "affiliation", "institutions", "institution", "organizations"), "affiliations"),
    (("abstract", "summary"), "abstract"),
    (("keywords", "keyword", "indextems", "indexters", "keyterms"), "keywords"),
    (("doi",), "doi"),
    (("arxiv", "arxivid"), "arxiv"),
    (("doi", "arxiv", "arxivid", "identifier", "identifiers", "pubid"), "identifiers"),
    (("npages", "pagecount", "numberofpages", "totalpages", "pagescount"), "n_pages"),
    (("nsections", "sectioncount", "numberofsections", "sectionscount"), "n_sections"),
    (("ntables", "tablecount", "numberoftables", "tablescount"), "n_tables"),
    (("nfigures", "figurecount", "numberoffigures", "figurescount"), "n_figures"),
    (("nequations", "equationcount", "numberofequations"), "n_equations"),
    (("nreferences", "referencecount", "numberofreferences", "bibliographycount"), "n_references"),
    (("nblocks", "blockcount", "numberofblocks"), "n_blocks"),
    (("charcount", "charactercount", "numchars"), "characters"),
    (("sections", "sectionlist", "chapters", "headings", "structure", "outline", "toc", "sectiontree"), "sections"),
    (("paragraphs", "paragraphlist", "paras"), "paragraphs"),
    (("answers", "answer", "qa", "qas", "questionanswers", "questionanswer", "responses",
      "questionsandanswers", "questions"), "answers"),
    (("text", "fulltext", "body", "content", "articletext", "plaintext", "rawtext", "fullcontent"), "full_text"),
    (("blocks", "elements", "layout", "contentblocks", "units"), "blocks"),
    (("tables", "tablelist", "tablesdata"), "tables"),
    (("figures", "figurelist", "images", "image"), "figures"),
    (("equations", "equationlist", "formulas", "formula", "math", "maths"), "equations"),
    (("references", "referencelist", "bibliography", "citations", "citedworks", "refs"), "references"),
    (("footnotes", "footnote", "notes"), "footnotes"),
    (("headersfooters", "headers", "footers", "runningheaders", "pageheaders", "marginalia"), "headers_footers"),
    (("pages", "pagelist", "pageinfo", "pagesizes", "pagestructure"), "pages"),
    (("evidence", "sources", "locators", "provenance", "citationsources", "evidencemap"), "evidence"),
    (("status", "state", "runstatus", "completion", "outcome"), "status"),
    (("uncertainties", "uncertainty", "degradations", "limitations", "warnings", "issues", "risks"), "uncertainties"),
    (("metadata", "meta", "frontmatter", "paperinfo", "bibliographic"), "metadata"),
    (("stats", "statistics", "metrics", "quality", "coverage", "counts", "summarystats"), "stats"),
    (("document", "parseddocument", "doc", "paper", "article"), "document"),
    (("result", "parsed", "parse", "output", "structuredresult", "analysis", "fullresult"), "result"),
]


def _norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _canonical(name: str, description: str = "") -> str:
    n = _norm_name(name)
    d = _norm_name(description)
    for keys, target in _SYNONYMS:
        for key in keys:
            if n == key:
                return target
    for keys, target in _SYNONYMS:
        for key in keys:
            if len(key) >= 5 and (key in n or key in d):
                return target
    return ""


class Synthesizer:
    def __init__(self, pack: Dict[str, Any], case: Dict[str, Any], evidence: Dict[str, Any]):
        self.pack = pack or {}
        self.case = case or {}
        self.evidence = evidence or {}
        self.doc = (self.pack.get("document") or {})
        self.blocks = self.pack.get("blocks") or []
        self.case_id = str(self.case.get("case_id") or self.case.get("id") or
                           self.pack.get("case_id") or "").strip()
        self.sources = self._sources()
        self.extra_degradations: List[Dict[str, Any]] = []
        self._answers: Optional[List[Dict[str, Any]]] = None
        self._answers_done = False

    # ---- helpers ------------------------------------------------------ #
    def _sources(self) -> List[Dict[str, Any]]:
        out = []
        for b in self.blocks[:400]:
            out.append({"locator": b.get("locator"), "page": b.get("page"), "kind": b.get("kind"),
                        "excerpt": (b.get("text") or "")[:200]})
        return out

    def paragraphs(self) -> List[Dict[str, Any]]:
        return [{"text": b.get("text", ""), "locator": b.get("locator"), "section": b.get("section", "")}
                for b in self.blocks if b.get("kind") == "paragraph"]

    def full_text(self) -> str:
        parts = []
        current = None
        for b in self.blocks:
            if b.get("kind") in ("header", "footer", "rotated", "marginal"):
                continue
            if b.get("page") != current:
                current = b.get("page")
                parts.append("\n\n## Page %s\n" % current)
            parts.append("[%s] %s" % (b.get("locator"), b.get("text", "")))
        return "\n".join(parts).strip()

    def answers(self) -> Optional[List[Dict[str, Any]]]:
        if not self._answers_done:
            value, degradations = qa_engine.answer_questions(self.pack, self.case)
            self._answers = value
            for d in degradations:
                if d not in self.extra_degradations:
                    self.extra_degradations.append(d)
            self._answers_done = True
        return self._answers

    def pages(self) -> List[Dict[str, Any]]:
        sizes = self.doc.get("page_sizes") or []
        out = []
        for i, size in enumerate(sizes, start=1):
            page_blocks = [b for b in self.blocks if b.get("page") == i]
            out.append({"page": i, "width": size[0] if len(size) > 0 else None,
                        "height": size[1] if len(size) > 1 else None,
                        "n_blocks": len(page_blocks),
                        "kinds": sorted({b.get("kind") for b in page_blocks})})
        return out

    def document(self) -> Dict[str, Any]:
        meta = self.doc.get("metadata") or {}
        return {
            "title": meta.get("title", ""),
            "authors": meta.get("authors", []),
            "authors_raw": meta.get("authors_raw", ""),
            "affiliations": meta.get("affiliations", []),
            "abstract": meta.get("abstract", ""),
            "keywords": meta.get("keywords", []),
            "identifiers": meta.get("identifiers", {}),
            "n_pages": self.doc.get("n_pages"),
            "sections": self.doc.get("sections", []),
            "outline": self.doc.get("outline", []),
            "tables": self.doc.get("tables", []),
            "figures": self.doc.get("figures", []),
            "equations": self.doc.get("equations", []),
            "references": self.doc.get("references", []),
            "stats": self.doc.get("stats", {}),
        }

    def canonical(self, key: str, ftype: str) -> Any:
        meta = self.doc.get("metadata") or {}
        if ftype in ("number", "integer"):
            counts = {"pages": self.doc.get("n_pages"),
                      "sections": len(self.doc.get("sections") or []),
                      "tables": len(self.doc.get("tables") or []),
                      "figures": len(self.doc.get("figures") or []),
                      "equations": len(self.doc.get("equations") or []),
                      "references": len(self.doc.get("references") or [])}
            if key in counts and counts[key] is not None:
                return counts[key]
        if key == "case_id":
            return self.case_id
        if key == "title":
            return meta.get("title", "")
        if key == "authors":
            if ftype == "string":
                return meta.get("authors_raw", "")
            return meta.get("authors", [])
        if key == "affiliations":
            return meta.get("affiliations", []) if ftype != "string" else "; ".join(meta.get("affiliations", []))
        if key == "abstract":
            return meta.get("abstract", "")
        if key == "keywords":
            return meta.get("keywords", []) if ftype != "string" else "; ".join(meta.get("keywords", []))
        if key == "identifiers":
            return meta.get("identifiers", {})
        if key in ("doi", "arxiv"):
            value = (meta.get("identifiers") or {}).get(key, "")
            return value if ftype == "string" else value
        if key in ("n_pages", "n_sections", "n_tables", "n_figures", "n_equations",
                   "n_references", "n_blocks", "characters"):
            stats = self.doc.get("stats") or {}
            if key == "n_pages":
                return self.doc.get("n_pages")
            if key in stats:
                return stats[key]
            counts = {"n_sections": len(self.doc.get("sections") or []),
                      "n_tables": len(self.doc.get("tables") or []),
                      "n_figures": len(self.doc.get("figures") or []),
                      "n_equations": len(self.doc.get("equations") or []),
                      "n_references": len(self.doc.get("references") or []),
                      "n_blocks": len(self.blocks),
                      "characters": stats.get("characters", 0)}
            return counts.get(key)
        if key == "sections":
            if ftype == "string":
                return _outline_text(self.doc.get("sections", []))
            if "outline" in _norm_name(str(self.pack.get("requested_field", ""))):
                return self.doc.get("outline", [])
            return self.doc.get("sections", [])
        if key == "paragraphs":
            return self.paragraphs() if ftype != "string" else self.full_text()
        if key == "full_text":
            return self.full_text() if ftype != "array" else self.paragraphs()
        if key == "answers":
            return self.answers()
        if key == "blocks":
            return self.blocks
        if key == "tables":
            return self.doc.get("tables", [])
        if key == "figures":
            return self.doc.get("figures", [])
        if key == "equations":
            return self.doc.get("equations", [])
        if key == "references":
            return self.doc.get("references", [])
        if key == "footnotes":
            return self.doc.get("footnotes", [])
        if key == "headers_footers":
            return self.doc.get("headers_footers", [])
        if key == "pages":
            return self.pages()
        if key == "evidence":
            return self.sources
        if key == "status":
            return self.doc.get("status") or self.pack.get("status") or "partial"
        if key == "uncertainties":
            return [{"kind": d.get("kind"), "detail": d.get("detail"), "pages": d.get("pages")}
                    for d in (self.pack.get("degradations") or [])]
        if key == "metadata":
            return meta
        if key == "stats":
            return self.doc.get("stats", {})
        if key == "document":
            return self.document() if ftype != "string" else self.full_text()
        if key == "result":
            if ftype == "string":
                return self.full_text()
            out = self.document()
            out["blocks"] = self.blocks
            out["degradations"] = self.pack.get("degradations", [])
            return out
        return None


def _outline_text(sections: List[Dict[str, Any]]) -> str:
    lines = []
    for s in sections:
        lines.append("%s%s (%s)" % ("  " * max(0, int(s.get("level", 1)) - 1), s.get("heading"), s.get("locator")))
    return "\n".join(lines)


def _coerce(value: Any, ftype: str) -> Any:
    if value is None:
        return None
    if ftype in ("string",) and not isinstance(value, str):
        if isinstance(value, (list, tuple)):
            if all(isinstance(v, str) for v in value):
                return "; ".join(value)
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    if ftype == "array" and not isinstance(value, list):
        return [value]
    if ftype in ("object",) and not isinstance(value, dict):
        return {"value": value}
    if ftype in ("number", "integer") and isinstance(value, str):
        try:
            return float(value) if ftype == "number" else int(float(value))
        except ValueError:
            return value
    if ftype == "boolean" and not isinstance(value, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "1")
        return bool(value)
    return value


def _item_transform(item: Any, schema: Optional[Field]) -> Any:
    if schema is None or not schema.children:
        return item
    if not isinstance(item, dict):
        return item
    out = {}
    for child in schema.children:
        key = child.name
        value = _pick_item_value(item, key)
        if child.children or (child.item_schema and child.item_schema.children):
            value = _item_transform(value, child)
        elif child.type == "array" and isinstance(value, str):
            value = [value]
        out[key] = _coerce(value, child.type)
    return out


def _pick_item_value(item: Dict[str, Any], key: str) -> Any:
    norm = _norm_name(key)
    if key in item:
        return item[key]
    aliases = {
        "heading": ["heading", "title", "text", "name"],
        "title": ["title", "heading", "text"],
        "level": ["level", "depth"],
        "number": ["number", "index", "id"],
        "locator": ["locator", "location", "source", "ref"],
        "paragraphs": ["paragraphs", "texts", "content"],
        "text": ["text", "content", "raw"],
        "caption": ["caption", "text", "title"],
        "rows": ["rows", "cells", "data"],
        "raw": ["raw", "text"],
        "page": ["page", "pageno", "number"],
        "label": ["label", "name"],
        "kind": ["kind", "type"],
        "method": ["method", "technique"],
        "reliable": ["reliable", "confidence_ok"],
        "year": ["year"],
        "question": ["question", "query", "q"],
        "answer": ["answer", "response", "value"],
        "excerpt": ["excerpt", "evidence", "quote", "snippet"],
        "locator": ["locator", "location", "source", "ref"],
    }
    for alias in aliases.get(norm, []):
        if alias in item:
            return item[alias]
    for k, v in item.items():
        if _norm_name(k) == norm:
            return v
    return None


def synthesize(contract: Contract, syn: Synthesizer) -> Tuple[Dict[str, Any], Dict[str, str], List[str]]:
    """Return (values, sources, unfilled_paths)."""
    values: Dict[str, Any] = {}
    sources: Dict[str, str] = {}
    unfilled: List[str] = []
    for f in contract.fields:
        value, how = _field_value(f, syn)
        if value is None:
            values[f.name] = None
            unfilled.append(f.name)
        else:
            values[f.name] = value
            sources[f.name] = how
    return values, sources, unfilled


def _field_value(f: Field, syn: Synthesizer) -> Tuple[Any, str]:
    if f.children:
        obj = {}
        any_value = False
        for child in f.children:
            value, how = _field_value(child, syn)
            obj[child.name] = value
            if value is not None:
                any_value = True
        return (obj if any_value else None), "object built from child fields"
    key = _canonical(f.name, f.description)
    if not key:
        # description may name a canonical concept even when the field name does not
        key = _canonical("", f.description)
    if not key:
        return None, "unmapped field name"
    ftype = f.type or "unknown"
    value = syn.canonical(key, ftype)
    if value is None:
        return None, "canonical source '%s' unavailable" % key
    if ftype == "array" and f.item_schema is not None and isinstance(value, list):
        schema = f.item_schema
        if schema.type == "string" and not schema.children:
            value = [(v.get("text") if isinstance(v, dict) else str(v)) for v in value]
        else:
            value = [_item_transform(v, schema) for v in value]
    elif ftype == "object" and isinstance(value, dict) and f.item_schema is not None:
        value = _item_transform(value, f.item_schema)
    return _coerce(value, ftype), "canonical source '%s' (%s)" % (key, ftype)


# --------------------------------------------------------------------------- #
# result assembly + validation
# --------------------------------------------------------------------------- #


def build_result(case: Dict[str, Any], pack: Dict[str, Any], evidence: Dict[str, Any],
                 patch: Optional[Dict[str, Any]] = None,
                 requested_status: str = "") -> Tuple[Dict[str, Any], Dict[str, Any]]:
    contract = normalize_contract(case)
    syn = Synthesizer(pack, case, evidence)
    pack_status = str(pack.get("status") or "failed")
    values, sources, unfilled = synthesize(contract, syn)
    patched = []
    for path, value in _iter_patches(patch):
        if not path:
            continue
        _apply_patch(values, contract, path, value)
        patched.append(path)
        if path in unfilled:
            unfilled.remove(path)
    if any(p == "answers" or p.startswith("answers.") for p in patched):
        # the agent supplied the answers explicitly; the auto-answer "no question
        # text" note no longer applies (unanswered-question notes are kept)
        syn.extra_degradations = [d for d in syn.extra_degradations
                                  if d.get("kind") != "no_case_questions"]
    degradations = list(pack.get("degradations") or [])
    degradations.extend(syn.extra_degradations)

    missing_required = _missing_required(contract, values)
    reported_fields = set()
    for path in unfilled:
        degradations.append({"kind": "contract_field_unfilled", "field": path,
                             "detail": "the parser could not map this field; see contract_report.json"})
        reported_fields.add(path)
    for path in missing_required:
        if path in reported_fields:
            continue
        degradations.append({"kind": "required_field_unfilled", "field": path,
                             "detail": "required contract field is null/empty; result cannot be complete"})
        reported_fields.add(path)

    final_status = _decide_status(pack_status, missing_required, degradations, requested_status)
    # one truth source: every declared status field and the top-level status are
    # derived from the same computed value
    for f in contract.fields:
        if _canonical(f.name, f.description) == "status":
            values[f.name] = final_status

    result: Dict[str, Any] = {}
    for f in contract.fields:
        result[f.name] = values.get(f.name)
    if not contract.fields:
        result.update(syn.document())
        result["blocks"] = syn.blocks
    for key, value in values.items():
        if key not in result and "." not in key:
            result[key] = value
    case_id = syn.case_id
    result["case_id"] = case_id
    result["status"] = final_status
    meta_key = META_KEY
    if any(f.name == META_KEY for f in contract.fields):
        meta_key = "_" + META_KEY
    result[meta_key] = {
        "case_id": case_id,
        "status": final_status,
        "sources": syn.sources[:200],
        "degradations": degradations,
        "contract": {
            "shape": contract.raw_shape,
            "fields": [f.name for f in contract.fields],
            "unfilled": unfilled,
            "required_missing": missing_required,
            "patched": patched,
            "warnings": contract.warnings,
        },
        "run": {
            "generated_at": util.now_iso(),
            "generator": "pdflit make_result",
            "backend": (pack.get("backend") or {}).get("name"),
            "backend_version": (pack.get("backend") or {}).get("version"),
            "elapsed_seconds": (pack.get("timing") or {}).get("elapsed_seconds"),
            "documents": 1 + len(pack.get("documents") or []),
        },
        "integrity": {
            "sha256": (pack.get("input") or {}).get("sha256"),
            "source_pages": (pack.get("document") or {}).get("n_pages"),
        },
    }
    report = _contract_report(contract, values, sources, unfilled, missing_required, final_status, pack)
    return result, report


def set_status(result: Dict[str, Any], status: str) -> None:
    """Keep the top-level status and submission_meta.status identical."""
    result["status"] = status
    for key in (META_KEY, "_" + META_KEY):
        meta = result.get(key)
        if isinstance(meta, dict):
            meta["status"] = status


def _is_empty(value: Any) -> bool:
    """A required value is missing only when it is null (or a blank string).

    Empty arrays/objects are valid answers ("no tables", "no uncertainties") and
    must not force a partial status; `null` from an unfillable field does.
    """
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _missing_required(contract: Contract, values: Dict[str, Any]) -> List[str]:
    missing: List[str] = []
    for f in contract.fields:
        value = values.get(f.name)
        if f.required and _is_empty(value):
            missing.append(f.name)
        if isinstance(value, dict) and f.children:
            for child in f.children:
                if child.required and _is_empty(value.get(child.name)):
                    missing.append(f.name + "." + child.name)
    return missing


def _iter_patches(patch: Any) -> Iterable[Tuple[str, Any]]:
    if isinstance(patch, dict):
        for key, value in patch.items():
            if isinstance(value, dict) and "value" in value and ("field" in value or "path" in value):
                yield str(value.get("field") or value.get("path")), value.get("value")
            else:
                yield str(key), value
    elif isinstance(patch, list):
        for item in patch:
            if isinstance(item, dict):
                yield str(item.get("field") or item.get("path") or ""), item.get("value")


def _apply_patch(values: Dict[str, Any], contract: Contract, path: str, value: Any) -> None:
    top = path.split(".")[0]
    f = next((x for x in contract.fields if x.name == top), None)
    if f is None or "." not in path:
        values[top if f is not None else path] = value
        return
    if not f.children:
        values[path] = value
        return
    node = values.get(top)
    if not isinstance(node, dict):
        node = {}
        values[top] = node
    parts = path.split(".")[1:]
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value


def _decide_status(pack_status: str, missing_required: List[str],
                   degradations: List[Dict[str, Any]], requested: str) -> str:
    if pack_status == "failed":
        base = "failed"
    elif missing_required or degradations:
        base = "partial"
    else:
        base = "complete"
    if requested in ("complete", "partial", "failed"):
        if requested == "complete" and base != "complete":
            return base
        if requested == "failed":
            return "failed"
        if requested == "partial" and base == "complete":
            return "partial"
    return base


def _contract_report(contract: Contract, values: Dict[str, Any], sources: Dict[str, str],
                     unfilled: List[str], missing_required: List[str], status: str,
                     pack: Dict[str, Any]) -> Dict[str, Any]:
    fields = []
    for f in contract.fields:
        value = values.get(f.name)
        preview = ""
        if not _is_empty(value):
            preview = json.dumps(value, ensure_ascii=False)[:300]
        fields.append({
            "name": f.name,
            "type": f.type,
            "required": f.required,
            "filled": not _is_empty(value),
            "source": sources.get(f.name, ""),
            "preview": preview,
        })
    filled = sum(1 for f in fields if f["filled"])
    return {
        "status": status,
        "contract_shape": contract.raw_shape,
        "n_fields": len(contract.fields),
        "n_filled": filled,
        "unfilled": unfilled,
        "required_missing": missing_required,
        "fields": fields,
        "degradations": pack.get("degradations", []),
        "status_consistent": True,
        "hint": ("If a field is unfilled, write a patch JSON {field_path: value} and rerun "
                 "make_result.py --patch patch.json. Carry a locator and a verbatim excerpt "
                 "for any answer that needs evidence; fields without evidence stay null."),
    }


# --------------------------------------------------------------------------- #
# verification
# --------------------------------------------------------------------------- #


def validate_result(result: Dict[str, Any], case: Dict[str, Any], evidence: Dict[str, Any],
                    page_text: Optional[Dict[int, str]] = None) -> Dict[str, Any]:
    violations: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    contract = normalize_contract(case)
    case_id = str(result.get("case_id") or "").strip()
    expected = str(case.get("case_id") or case.get("id") or "").strip()
    if not case_id:
        violations.append({"code": "missing_case_id", "detail": "result.json has no top-level case_id"})
    elif expected and case_id != expected:
        violations.append({"code": "case_id_mismatch", "detail": "%r != %r" % (case_id, expected)})

    missing: List[str] = []
    for f in contract.fields:
        if f.name not in result:
            violations.append({"code": "contract_field_absent", "detail": f.name})
            continue
        if f.required and _is_empty(result.get(f.name)):
            missing.append(f.name)
        value = result.get(f.name)
        if value is not None:
            declared = f.type
            actual = _type_of(value)
            if declared in ("string", "number", "integer", "boolean", "array", "object"):
                ok = actual == declared or (declared == "integer" and actual == "number")
                if not ok:
                    warnings.append({"code": "type_mismatch", "detail": "%s: declared %s, got %s"
                                     % (f.name, declared, actual)})
        if isinstance(value, dict) and f.children:
            for child in f.children:
                if child.required and _is_empty(value.get(child.name)):
                    missing.append(f.name + "." + child.name)

    missing = sorted(set(missing))
    meta = result.get(META_KEY) or {}
    status = str(meta.get("status") or "")
    top_status = str(result.get("status") or "")
    degradations = meta.get("degradations") or []
    if not top_status:
        violations.append({"code": "missing_top_level_status",
                           "detail": "result.json has no top-level status field"})
    elif top_status != status:
        violations.append({"code": "status_mismatch",
                           "detail": "top-level status=%r but submission_meta.status=%r" % (top_status, status)})
    if status == "complete" and degradations:
        violations.append({"code": "dishonest_status",
                           "detail": "status=complete but %d degradation(s) recorded" % len(degradations)})
    if status == "complete" and missing:
        violations.append({"code": "complete_with_missing_fields", "detail": str(missing)})
    if missing and top_status == "complete":
        violations.append({"code": "top_status_complete_with_missing", "detail": str(missing)})
    if status not in ("complete", "partial", "failed"):
        warnings.append({"code": "unknown_status", "detail": repr(status)})

    anchors = _verify_anchors(result, evidence, warnings)
    if not evidence:
        warnings.append({"code": "no_evidence", "detail": "evidence.json missing; anchoring skipped"})
    if anchors["checked"] and anchors["ok"] < anchors["checked"]:
        violations.append({"code": "anchor_mismatch",
                           "detail": "%d/%d anchored texts did not match the source verbatim"
                                     % (anchors["checked"] - anchors["ok"], anchors["checked"])})

    return {
        # required fields are a hard gate: a partial result with a required
        # field empty is acceptable to keep, but not "valid" (exit code non-zero)
        "ok": not violations and not missing,
        "violations": violations,
        "warnings": warnings,
        "coverage": {
            "contract_fields": len(contract.fields),
            "present": sum(1 for f in contract.fields if f.name in result),
            "non_null": sum(1 for f in contract.fields if not _is_empty(result.get(f.name))),
            "required_missing": missing,
        },
        "anchors": anchors,
        "status": status,
        "top_level_status": top_status,
    }


def _verify_anchors(result: Any, evidence: Dict[str, Any], warnings: List[Dict[str, Any]]) -> Dict[str, Any]:
    checked = 0
    ok = 0
    locator_count = 0
    seen = set()
    mismatches: List[Dict[str, Any]] = []

    def check_text(locator: str, field: str, text: Any, raw: bool = False) -> None:
        nonlocal checked, ok
        if not isinstance(text, str) or not text.strip() or not isinstance(locator, str):
            return
        key = (locator, field, text[:120])
        if key in seen:
            return
        seen.add(key)
        ev = evidence.get(locator) or {}
        source = (ev.get("text_raw") or ev.get("text") or "") if raw else (ev.get("text") or "")
        if not source:
            return
        checked += 1
        a = util.match_norm(text)
        b = util.match_norm(source)
        if a and a in b:
            ok += 1
        elif b and b in a:
            ok += 1
        else:
            mismatches.append({"locator": locator, "field": field,
                               "text": text[:160], "source": source[:160]})

    def walk(node: Any, parent: Optional[Dict[str, Any]] = None) -> None:
        nonlocal locator_count
        if isinstance(node, dict):
            loc = node.get("locator") or node.get("source_locator") or node.get("location")
            if isinstance(loc, str) and util.parse_locator(loc):
                locator_count += 1
                if isinstance(node.get("text_raw"), str):
                    check_text(loc, "text_raw", node["text_raw"], raw=True)
                elif isinstance(node.get("excerpt"), str) and node["excerpt"].strip():
                    # an explicit excerpt is the evidence: a natural-language
                    # answer is allowed as long as the excerpt is verbatim
                    check_text(loc, "excerpt", node["excerpt"])
                else:
                    for key in ("text", "caption", "raw", "title", "answer", "value"):
                        if key in node and isinstance(node[key], str):
                            check_text(loc, key, node[key])
            for value in node.values():
                walk(value, node)
        elif isinstance(node, list):
            for value in node:
                walk(value, parent)

    walk(result)
    return {"checked": checked, "ok": ok, "locators": locator_count, "mismatches": mismatches[:20]}
