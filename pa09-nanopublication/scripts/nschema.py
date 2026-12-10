# -*- coding: utf-8 -*-
"""nschema — a small, dependency-free JSON Schema validator (draft-07 subset).

Why not `jsonschema`: the evaluation image may not have it, and the skill must run
on the standard library alone.  The subset below is what `schema.json` uses, and a
validator that refuses unknown keywords would be worse than one that ignores them,
so unknown keywords are listed in `warnings` instead of silently accepted.

Supported: type, required, properties, additionalProperties (bool|schema),
patternProperties, items, enum, const, minItems, maxItems, uniqueItems,
minLength, maxLength, pattern, minimum, maximum, exclusiveMin/Max,
allOf, anyOf, oneOf, definitions/$ref (local only).
"""
from __future__ import annotations

import json
import re

TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "null": type(None),
}
KNOWN = {
    "$schema", "$id", "title", "description", "type", "required", "properties",
    "additionalProperties", "patternProperties", "items", "enum", "const", "minItems",
    "maxItems", "uniqueItems", "minLength", "maxLength", "pattern", "minimum",
    "maximum", "exclusiveMinimum", "exclusiveMaximum", "allOf", "anyOf", "oneOf",
    "definitions", "$ref", "examples", "default", "format", "propertyOrder", "note",
}


def _resolve_ref(root: dict, ref: str) -> dict | None:
    if not ref.startswith("#/"):
        return None
    node = root
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _type_ok(value, expected: str) -> bool:
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    py = TYPES.get(expected)
    return py is not None and isinstance(value, py)


def validate(instance, schema: dict, *, root: dict | None = None, path: str = "$") -> list[dict]:
    """Return a list of {"path", "keyword", "message"} violations."""
    root = root if root is not None else schema
    errors: list[dict] = []

    def err(keyword: str, message: str) -> None:
        errors.append({"path": path, "keyword": keyword, "message": message})

    if not isinstance(schema, dict):
        return errors

    if "$ref" in schema:
        target = _resolve_ref(root, str(schema["$ref"]))
        if target is None:
            err("$ref", f"unresolved reference {schema['$ref']!r}")
            return errors
        return validate(instance, target, root=root, path=path)

    if "const" in schema and instance != schema["const"]:
        err("const", f"expected constant {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        err("enum", f"value {instance!r} not in {schema['enum']}")

    if "type" in schema:
        expected = schema["type"]
        options = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(instance, option) for option in options):
            err("type", f"expected {expected}, got {type(instance).__name__}")
            return errors

    if isinstance(instance, dict):
        for name in schema.get("required", []) or []:
            if name not in instance:
                errors.append({"path": f"{path}.{name}", "keyword": "required",
                               "message": "required property missing"})
        properties = schema.get("properties") or {}
        pattern_props = schema.get("patternProperties") or {}
        for key, value in instance.items():
            child_path = f"{path}.{key}"
            if key in properties:
                errors.extend(validate(value, properties[key], root=root, path=child_path))
                continue
            matched = False
            for pattern, subschema in pattern_props.items():
                if re.search(pattern, key):
                    matched = True
                    errors.extend(validate(value, subschema, root=root, path=child_path))
            if matched:
                continue
            additional = schema.get("additionalProperties", True)
            if additional is False:
                errors.append({"path": child_path, "keyword": "additionalProperties",
                               "message": "property not allowed"})
            elif isinstance(additional, dict):
                errors.extend(validate(value, additional, root=root, path=child_path))

    if isinstance(instance, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for index, value in enumerate(instance):
                errors.extend(validate(value, items, root=root, path=f"{path}[{index}]"))
        elif isinstance(items, list):
            for index, value in enumerate(instance):
                if index < len(items):
                    errors.extend(validate(value, items[index], root=root, path=f"{path}[{index}]"))
        if "minItems" in schema and len(instance) < schema["minItems"]:
            err("minItems", f"{len(instance)} < {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            err("maxItems", f"{len(instance)} > {schema['maxItems']}")
        if schema.get("uniqueItems"):
            seen = set()
            for value in instance:
                marker = json.dumps(value, sort_keys=True, ensure_ascii=False)
                if marker in seen:
                    err("uniqueItems", "duplicate array item")
                    break
                seen.add(marker)

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            err("minLength", f"length {len(instance)} < {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            err("maxLength", f"length {len(instance)} > {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            err("pattern", f"value does not match {schema['pattern']!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            err("minimum", f"{instance} < {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            err("maximum", f"{instance} > {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            err("exclusiveMinimum", f"{instance} <= {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            err("exclusiveMaximum", f"{instance} >= {schema['exclusiveMaximum']}")

    for subschema in schema.get("allOf", []) or []:
        errors.extend(validate(instance, subschema, root=root, path=path))
    if "anyOf" in schema:
        if not any(not validate(instance, sub, root=root, path=path) for sub in schema["anyOf"]):
            err("anyOf", "value does not satisfy any alternative")
    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if not validate(instance, sub, root=root, path=path))
        if matches != 1:
            err("oneOf", f"satisfies {matches} alternatives, expected exactly 1")

    unknown = sorted(set(schema) - KNOWN)
    if unknown:
        errors.append({"path": path, "keyword": "unknownKeyword",
                       "message": f"unsupported keywords ignored: {unknown}"})
    return errors


def summarise(errors: list[dict], limit: int = 20) -> dict:
    real = [e for e in errors if e["keyword"] != "unknownKeyword"]
    unknown = [e for e in errors if e["keyword"] == "unknownKeyword"]
    return {
        "ok": not real,
        "violations": real[:limit],
        "violation_count": len(real),
        "unsupported_keywords": unknown[:5],
    }
