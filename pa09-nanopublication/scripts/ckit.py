# -*- coding: utf-8 -*-
"""ckit — contract kit prototype (reference implementation, not a submission).

One file, standard library only. It exists to prove four lightweight mechanisms
that every challenge skill in this contest needs:

  1. dynamic output_contract  -> normalize an unknown contract shape, never hardcode field names
  2. source locators          -> one canonical, parseable pointer from result back to the source
  3. result validation        -> field coverage, declared types, locator well-formedness
  4. honest degradation       -> "complete" with a degradation is a violation, not a note

Design rules
  - The contract shape is unknown at authoring time, so normalization is tolerant and
    records what it saw. Nothing is invented: a field the skill cannot fill is emitted as
    null and listed in `submission_meta.degradations`.
  - Metadata lives under one reserved key (`submission_meta`) so contract fields stay
    at the top level of result.json exactly as the contract names them.

This module is deliberately small. It is meant to be copied into a skill's scripts/
directory, not imported across skills.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

META_KEY = "submission_meta"
LOCATOR_RE = re.compile(r"^p(?P<page>\d+):b(?P<block>\d+)(?::c(?P<start>\d+)-(?P<end>\d+))?$")

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_FORBIDDEN_FOR_MISSING = {STATUS_COMPLETE}

# --------------------------------------------------------------------------- #
# 1. dynamic output_contract
# --------------------------------------------------------------------------- #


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
    strict: bool = False  # additionalProperties: false -> no undeclared top-level keys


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


def _walk_spec_list(items: Iterable[Any], prefix: str, out: list[FieldSpec]) -> None:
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
            # keep the parent path too: a declared object may legitimately be filled as a whole
            out.append(
                FieldSpec(
                    path=f"{prefix}{name}",
                    type=str(item.get("type") or "object").lower(),
                    required=bool(item.get("required", True)),
                    description=str(item.get("description") or item.get("desc") or ""),
                )
            )
            _walk_spec_list(child if isinstance(child, list) else _walk_dict_spec(child), f"{prefix}{name}.", out)
            continue
        out.append(
            FieldSpec(
                path=f"{prefix}{name}",
                type=str(item.get("type") or "unknown").lower(),
                required=bool(item.get("required", True)),
                description=str(item.get("description") or item.get("desc") or ""),
            )
        )


def _walk_dict_spec(mapping: dict) -> list[dict]:
    """Turn {name: type-or-spec} into the list form used by _walk_spec_list."""
    items = []
    for key, value in mapping.items():
        if isinstance(value, str) and value.lower() in {"string", "number", "integer", "boolean", "array", "object"}:
            items.append({"name": key, "type": value})
        elif isinstance(value, dict):
            spec = {"name": key}
            spec.update({k: v for k, v in value.items() if k in {"type", "required", "description", "desc", "fields", "properties"}})
            if "type" in spec:
                spec["type"] = str(spec["type"]).lower()
            items.append(spec)
        elif isinstance(value, list):
            items.append({"name": key, "type": "array"})
        else:
            items.append({"name": key, "type": _type_of(value)})
    return items


def normalize_contract(case: dict) -> Contract:
    """Accept the shapes a platform case can plausibly carry; never assume one."""
    contract = Contract()
    raw = None
    for key in ("output_contract", "outputContract", "outputs", "expected_outputs"):
        if isinstance(case.get(key), (dict, list)):
            raw = case[key]
            break
    if raw is None:
        contract.raw_shape = "absent"
        contract.warnings.append("no output_contract in case.json; every field must come from task.md, so record it explicitly")
        return contract

    if isinstance(raw, list):
        contract.raw_shape = "list"
        _walk_spec_list(raw, "", contract.fields)
    else:
        if isinstance(raw.get("fields"), (list, dict)):
            contract.raw_shape = "dict-with-fields"
            fields = raw["fields"]
            if isinstance(fields, dict):
                _walk_spec_list(_walk_dict_spec(fields), "", contract.fields)
            else:
                _walk_spec_list(fields, "", contract.fields)
        elif isinstance(raw.get("properties"), dict):
            contract.raw_shape = "json-schema"
            required = set(raw.get("required") or [])
            specs = _walk_dict_spec(raw["properties"])
            for spec in specs:
                if "required" not in spec:
                    spec["required"] = spec["name"] in required
            _walk_spec_list(specs, "", contract.fields)
            # required keys that were not described in `properties` are still declared fields
            known = {spec.path for spec in contract.fields}
            for name in sorted(required - known):
                contract.fields.append(FieldSpec(path=str(name)))
                contract.warnings.append(f"required field {name!r} had no property schema; kept as a field")
        else:
            contract.raw_shape = "dict-name-spec"
            _walk_spec_list(_walk_dict_spec(raw), "", contract.fields)

    if raw.get("additionalProperties") is False if isinstance(raw, dict) else False:
        contract.strict = True  # caller must not add undeclared top-level keys
    if not contract.fields:
        contract.warnings.append(f"contract present ({contract.raw_shape}) but no field could be normalized")
    return contract


# --------------------------------------------------------------------------- #
# 2. source locators
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Locator:
    page: int
    block: int
    start: int | None = None
    end: int | None = None

    def __str__(self) -> str:
        base = f"p{self.page}:b{self.block}"
        if self.start is not None and self.end is not None:
            return f"{base}:c{self.start}-{self.end}"
        return base

    @staticmethod
    def parse(text: str) -> "Locator | None":
        if not isinstance(text, str):
            return None
        m = LOCATOR_RE.match(text.strip())
        if not m:
            return None
        start = int(m.group("start")) if m.group("start") is not None else None
        end = int(m.group("end")) if m.group("end") is not None else None
        if start is not None and end is not None and end < start:
            return None
        return Locator(int(m.group("page")), int(m.group("block")), start, end)


def collect_locators(value: Any, found: list[str] | None = None) -> list[str]:
    """Every string that looks like a locator, anywhere in a result."""
    found = [] if found is None else found
    if isinstance(value, str):
        if value.startswith("p") and LOCATOR_RE.match(value.strip()):
            found.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            collect_locators(v, found)
    elif isinstance(value, list):
        for v in value:
            collect_locators(v, found)
    return found


# --------------------------------------------------------------------------- #
# 3. result assembly + 4. honest degradation
# --------------------------------------------------------------------------- #


def _nested_lookup(values: dict, path: str) -> tuple[bool, Any]:
    """Resolve 'a.b' as values['a']['b'] (and, as a fallback, the literal dotted key)."""
    if path in values:
        return True, values[path]
    node: Any = values
    for part in path.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return False, None
    return True, node


def build_result(
    case: dict,
    values: dict,
    *,
    status: str,
    sources: list[dict] | None = None,
    degradations: list[dict] | None = None,
    run: dict | None = None,
) -> dict:
    """Assemble result.json: contract fields at top level, honesty under META_KEY."""
    contract = normalize_contract(case)
    case_id = str(case.get("case_id") or case.get("id") or "").strip()
    degradations = list(degradations or [])
    result: dict[str, Any] = {}
    for spec in contract.fields:
        found, value = _nested_lookup(values, spec.path)
        if found:
            result[spec.path] = value
        else:
            result[spec.path] = None
            degradations.append({"field": spec.path, "reason": "not produced by this run"})
    result[META_KEY] = {
        "case_id": case_id,
        "status": status,
        "sources": list(sources or []),
        "degradations": degradations,
        "run": dict(run or {}),
        "contract_shape": contract.raw_shape,
        "contract_warnings": contract.warnings,
        "contract_strict": contract.strict,
    }
    return result


def validate_result(result: dict, case: dict) -> dict:
    """Return {"ok": bool, "violations": [...], "warnings": [...]}."""
    violations: list[dict] = []
    warnings: list[dict] = []
    contract = normalize_contract(case)
    meta = result.get(META_KEY) or {}
    case_id = str(meta.get("case_id") or "").strip()

    if not case_id:
        violations.append({"code": "missing_case_id", "detail": "submission_meta.case_id is empty"})
    expected_case_id = str(case.get("case_id") or case.get("id") or "").strip()
    if expected_case_id and case_id and case_id != expected_case_id:
        violations.append({"code": "case_id_mismatch", "detail": f"{case_id!r} != {expected_case_id!r}"})

    status = str(meta.get("status") or "")
    degradations = meta.get("degradations") or []
    if status in STATUS_FORBIDDEN_FOR_MISSING and degradations:
        violations.append(
            {"code": "dishonest_status", "detail": f"status={status!r} but {len(degradations)} degradation(s) recorded"}
        )
    if status not in {STATUS_COMPLETE, STATUS_PARTIAL, "failed"}:
        warnings.append({"code": "unknown_status", "detail": f"status={status!r}"})

    missing_by_contract = []
    for spec in contract.fields:
        if spec.path not in result:
            missing_by_contract.append(spec.path)
            violations.append({"code": "contract_field_absent", "detail": spec.path})
            continue
        value = result[spec.path]
        if value is None:
            if spec.required:
                missing_by_contract.append(spec.path)
            continue
        declared = spec.type
        actual = _type_of(value)
        if declared in {"string", "number", "integer", "boolean", "array", "object"}:
            compatible = actual == declared or (declared == "integer" and actual == "number")
            if not compatible:
                violations.append({"code": "type_mismatch", "detail": f"{spec.path}: declared {declared}, got {actual}"})

    # every declared degradation must point at a real contract field or a real path
    field_paths = {s.path for s in contract.fields}
    for d in degradations:
        p = str(d.get("field") or "").strip()
        if not p:
            violations.append({"code": "degradation_without_field", "detail": json.dumps(d, ensure_ascii=False)[:120]})
        elif field_paths and p not in field_paths:
            warnings.append({"code": "degradation_unknown_field", "detail": p})

    # locators that do point back must be well formed
    for loc in collect_locators(result):
        if Locator.parse(loc) is None:
            violations.append({"code": "malformed_locator", "detail": loc})

    if status == STATUS_COMPLETE and missing_by_contract:
        violations.append(
            {"code": "complete_with_missing_fields", "detail": f"{len(missing_by_contract)} required field(s) empty"}
        )

    return {"ok": not violations, "violations": violations, "warnings": warnings}
