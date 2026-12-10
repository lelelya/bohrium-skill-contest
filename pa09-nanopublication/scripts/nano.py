#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nano.py — the single entry point of the pa09 Nanopublication skill.

    python3 nano.py probe     --case /input/case.json [--work /app/work]
    python3 nano.py all       --case /input/case.json --work /app/work --out /app/output
    python3 nano.py finalize  --case /input/case.json --work /app/work --out /app/output
    python3 nano.py selfcheck --case /input/case.json --work /app/work --out /app/output

`all` is the honest safety net: it produces a complete, schema-valid, evidence-bound
result without any model input (status is then `partial`).  `finalize` re-runs the
same assembly after a human or model has written `decisions.jsonl`, and upgrades the
result to `complete` when nothing had to be degraded.

Design rules
  * contract fields are never hard-coded: they are read from /input/case.json;
  * an assertion exists only if its evidence exists verbatim in the extracted text;
  * nothing is invented: unknown source fields stay null and are listed as
    uncertainties, not filled with plausible values.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.dont_write_bytecode = True  # never leave __pycache__ inside the submitted skill directory

import ckit  # noqa: E402
import ngrammar  # noqa: E402
import nlib  # noqa: E402
import nschema  # noqa: E402

SCHEMA_VERSION = "1.0"
SKILL_NAME = "nanopublication-assertion-forge"
LOCATOR_CONVENTION = ("p{1-based pdf page}:b{1-based reading-order block on that page}"
                      ":c{char start}-{char end inside that block}, after text normalisation "
                      f"({nlib.NORMALISATION})")
HARBOR_KEYS = ("case_id",)


# --------------------------------------------------------------------------- #
# asset loading
# --------------------------------------------------------------------------- #
def _asset(name: str) -> dict:
    path = os.path.join(HERE, name)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[warn] cannot load {name}: {exc}", file=sys.stderr)
        return {}


VOCAB = _asset("vocab.json")
SCHEMA = _asset("schema.json")
CONTRACT_MAP = _asset("contract_map.json")
RELATION_TYPES = [r["type"] for r in VOCAB.get("relations", []) if r.get("type")]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: str, payload) -> None:
    nlib.emit_json(path, payload)


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def log(message: str) -> None:
    print(message, flush=True)


# --------------------------------------------------------------------------- #
# stage 1: extract
# --------------------------------------------------------------------------- #
def stage_extract(case_path: str, work: str, max_paragraphs: int, max_candidates: int,
                  quiet: bool = False) -> dict:
    started = time.time()
    os.makedirs(work, exist_ok=True)
    case, case_warnings = nlib.load_case(case_path)
    materials, discovery = nlib.discover_material(case_path, case)
    # task.md is the other runtime input: if the case does not declare a contract, it may
    task_md = nlib.read_task_md(case_path)
    if task_md.get("path") and not isinstance(case.get("output_contract"), (dict, list)):
        found = nlib.contract_from_task_md(task_md.get("text") or "")
        if found is not None:
            case["output_contract"] = found
            case["output_contract_source"] = f"task.md ({os.path.basename(task_md['path'])})"
            case_warnings.append("output_contract was taken from task.md (case.json had none)")
    backend_notes: list[dict] = []
    doc = nlib.build_document(materials, backend_notes)
    nlib.sentence_index(doc)

    source = nlib.build_source(doc, case, doc.get("material"))
    grammar = ngrammar.extract_candidates(doc, case, VOCAB,
                                          max_paragraphs=max_paragraphs,
                                          max_candidates=max_candidates)

    corpus = {
        "material": doc.get("material"),
        "extra_materials": doc.get("extra_materials") or [],
        "backend": doc["backend"],
        "backend_errors": doc.get("backend_errors") or [],
        "backend_probes": backend_notes,
        "text_layer": doc["text_layer"],
        "normalisation": nlib.NORMALISATION,
        "locator_convention": LOCATOR_CONVENTION,
        "pages": doc["pages"],
        "total_chars": doc.get("total_chars", 0),
        "has_geometry": any(bool(b.get("x1")) for b in doc["blocks"]),
        "warnings": case_warnings + doc["warnings"],
        "discovery": discovery,
        "dropped_blocks": doc.get("dropped_blocks", [])[:80],
        "blocks": [{k: b[k] for k in ("block_id", "page", "locator_base", "section",
                                      "section_category", "kind", "text")} for b in doc["blocks"]],
        "sentences": list((doc.get("sentence_index") or {}).values()),
        "source": source,
    }
    candidates = {
        "candidates": grammar["candidates"],
        "dropped": grammar["dropped"],
        "focus_blocks": grammar["focus_blocks"],
        "notes": grammar["notes"],
        "stats": grammar["stats"],
        "vocab_version": grammar["vocab_version"],
    }
    _write(os.path.join(work, "corpus.json"), corpus)
    _write(os.path.join(work, "candidates.json"), candidates)
    digest = build_review_pack(case, corpus, candidates)
    _write_text(os.path.join(work, "REVIEW.md"), digest)
    if not os.path.exists(os.path.join(work, "decisions.jsonl")):
        _write_text(os.path.join(work, "decisions.template.jsonl"), DECISIONS_TEMPLATE)
    elapsed = round(time.time() - started, 2)
    case_id = str(case.get("case_id") or case.get("id") or "").strip()
    case_id_source = "case.json" if case_id else ""
    if not case_id:
        material_sha = str((doc.get("material") or {}).get("sha256") or "")
        if material_sha:
            case_id = f"derived-{material_sha[:12]}"
            case_id_source = "derived_from_material_sha256 (case.json carried no case_id)"
    state = {
        "case_path": os.path.abspath(case_path),
        "case_id": case_id,
        "case_id_source": case_id_source,
        "work": os.path.abspath(work),
        "extracted_at": _now(),
        "extract_seconds": elapsed,
        "counts": {
            "materials": len(materials),
            "blocks": len(corpus["blocks"]),
            "sentences": len(corpus["sentences"]),
            "focus_paragraphs": grammar["stats"]["focus_paragraphs"],
            "candidates": grammar["stats"]["candidates"],
            "dropped": grammar["stats"]["dropped"],
        },
        "text_layer": doc["text_layer"],
        "backend": doc["backend"],
        "task_md": {"path": task_md.get("path"), "sha256": task_md.get("sha256"),
                    "contract_source": case.get("output_contract_source")},
    }
    _write(os.path.join(work, "state.json"), state)
    if not quiet:
        log(f"[extract] case={state['case_id'] or '(no case_id)'} backend={doc['backend']} "
            f"text_layer={doc['text_layer']} blocks={len(corpus['blocks'])} "
            f"sentences={len(corpus['sentences'])} focus={grammar['stats']['focus_paragraphs']} "
            f"candidates={grammar['stats']['candidates']} dropped={grammar['stats']['dropped']} "
            f"in {elapsed}s")
        for warning in state["counts"] and corpus["warnings"][:4]:
            log(f"[extract] warning: {warning}")
        log(f"[extract] next: read {os.path.join(work, 'REVIEW.md')} and write decisions, "
            f"or run `nano.py finalize` now for the deterministic baseline")
    return {"case": case, "corpus": corpus, "candidates": candidates, "state": state,
            "case_warnings": case_warnings}


DECISIONS_TEMPLATE = """# decisions.jsonl — one JSON object per line, written by the model or a reviewer.
# Every line is optional: any candidate you do not mention keeps the deterministic draft.
# Required: either {"id": "<candidate id>", "keep": false, "reason": "..."} to drop it,
# or an object that may override any field of a kept candidate.
# To add an assertion the engine did not draft, give {"evidence": "p3:b4:s2", "text": "..."}:
# the evidence id is resolved to verbatim text, and `text` must be a substring of that
# sentence's block, otherwise the assertion is rejected instead of guessed.
#
# {"id": "C001", "keep": true, "text": "...", "subject": "...", "relation": "outperforms", "object": "...", "basis": "..."}
# {"id": "C004", "keep": false, "reason": "evidence is a caption, the number is in the table only"}
# {"evidence": "p3:b4:s2", "text": "...", "relation": "improves", "subject": "...", "object": "...", "basis": "..."}
"""


def build_review_pack(case: dict, corpus: dict, candidates: dict, budget: int = 7000) -> str:
    lines: list[str] = []
    lines.append("# REVIEW PACK — read this, then write decisions.jsonl\n")
    lines.append(f"case_id: {case.get('case_id') or case.get('id') or '(absent)'}")
    material = corpus.get("material") or {}
    lines.append(f"material: {material.get('file')} ({material.get('material_kind')}, "
                 f"{len(corpus.get('pages') or [])} pages, sha256 {str(material.get('sha256'))[:12]}…)")
    lines.append(f"backend: {corpus.get('backend')}  text_layer: {corpus.get('text_layer')}")
    stats = candidates.get("stats") or {}
    lines.append(f"scale: focus_paragraphs={stats.get('focus_paragraphs')} "
                 f"sentences={stats.get('sentences_in_focus')} candidates={stats.get('candidates')} "
                 f"dropped={stats.get('dropped')}")
    for note in (candidates.get("notes") or [])[:3]:
        lines.append(f"note: {note}")
    lines.append("\n## draft assertions (your job: keep / drop / correct)\n")
    used = sum(len(line) + 1 for line in lines)
    for candidate in candidates.get("candidates") or []:
        sro = candidate.get("sro") or {}
        claims = candidate.get("qualifiers") or {}
        block = [
            f'{candidate["cid"]} | {candidate["sid"]} | {candidate["section_category"]} | score={candidate["score"]}',
            f'  claim: {candidate["claim"][:240]}',
            f'  draft: subject={sro.get("subject")!r} relation={sro.get("relation")} object={sro.get("object")!r}',
        ]
        if claims:
            block.append("  qualifiers: " + ", ".join(f"{k}={v!r}" for k, v in list(claims.items())[:5]))
        if candidate.get("labels"):
            block.append("  flags: " + ", ".join(candidate["labels"]))
        chunk = "\n".join(block) + "\n"
        if used + len(chunk) > budget:
            lines.append(f"… {len(candidates.get('candidates') or [])} candidates total, truncated here; "
                         "the full list is in work/candidates.json\n")
            break
        lines.append(chunk)
        used += len(chunk)
    lines.append("\n## answer format\n")
    lines.append('Write /app/work/decisions.jsonl, one JSON object per line. Skip any candidate you')
    lines.append('agree with — the deterministic draft is kept. Examples:')
    lines.append('{"id":"C001","keep":true,"subject":"…","relation":"improves","object":"…","basis":"…"}')
    lines.append('{"id":"C005","keep":false,"reason":"figure number, not reported data"}')
    lines.append('{"evidence":"p3:b4:s2","text":"…","relation":"outperforms","subject":"…","object":"…","basis":"…"}')
    lines.append(f'  relation must be one of: {", ".join(RELATION_TYPES)}')
    lines.append('  subject/relation/object are strings; basis is one sentence on why the assertion holds.')
    lines.append('  `text` (optional) must be a verbatim substring of the evidence sentence — numbers and')
    lines.append('  hedges may not change. `evidence` accepts a corpus sentence id or a locator.')
    lines.append('  A line that cannot be parsed is reported and skipped; the rest still applies.')
    lines.append('  After writing, run: python3 /skills/weekly-skill/scripts/nano.py finalize '
                 '--case /input/case.json --work /app/work --out /app/output')
    lines.append(f'  (this copy lives in {HERE}; use that directory if the skill was installed elsewhere)')
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# decision parsing (tolerant on purpose)
# --------------------------------------------------------------------------- #
def parse_decisions(path: str) -> tuple[dict, list[dict], list[dict]]:
    """Return ({cid_or_key: decision}, parse_errors, extra_assertions)."""
    if not os.path.exists(path):
        return {}, [], []
    decisions: dict[str, dict] = {}
    extras: list[dict] = []
    errors: list[dict] = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue
            line = re.sub(r"^```[a-z]*", "", line)
            line = line.replace("```", "").strip()
            line = re.sub(r"^[-*]\s+", "", line)
            if not line:
                continue
            record = None
            if line.startswith("{"):
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    errors.append({"line": lineno, "error": f"json: {exc.msg}", "raw": line[:160]})
                    continue
            elif "|" in line:
                parts = [part.strip() for part in line.split("|")]
                record = {"id": parts[0]}
                keys = ["text", "subject", "relation", "object", "basis"]
                for key, value in zip(keys, parts[1:]):
                    if value:
                        record[key] = value
            if not isinstance(record, dict):
                errors.append({"line": lineno, "error": "not an object", "raw": line[:160]})
                continue
            record = _normalise_decision_keys(record)
            if record.get("evidence") and not record.get("id"):
                extras.append(record)
                continue
            key = record.get("id")
            if not key:
                errors.append({"line": lineno, "error": "no candidate id and no evidence id", "raw": line[:160]})
                continue
            decisions[str(key)] = record
    return decisions, errors, extras


KEYS = {
    "id": ("id", "cid", "candidate_id", "assertion_id", "claim_id"),
    "keep": ("keep", "enabled", "include", "accepted"),
    "drop": ("drop", "rejected", "remove"),
    "text": ("text", "claim", "assertion", "statement", "claim_text", "rewrite"),
    "subject": ("subject", "s", "subj"),
    "relation": ("relation", "rel", "r", "predicate"),
    "object": ("object", "o", "obj"),
    "qualifiers": ("qualifiers", "qualifier", "conditions", "scope"),
    "confidence": ("confidence", "score", "conf"),
    "basis": ("basis", "reason", "why", "rationale", "justification", "note"),
    "evidence": ("evidence", "evidence_id", "sid", "sentence_id", "evid"),
    "drop_reason": ("drop_reason", "reason_dropped"),
    "modality": ("modality", "strength"),
}


def _normalise_decision_keys(record: dict) -> dict:
    normalised: dict = {}
    lowered = {str(k).strip().lower(): v for k, v in record.items()}
    for canonical, aliases in KEYS.items():
        for alias in aliases:
            if alias in lowered:
                normalised[canonical] = lowered[alias]
                break
    for key, value in lowered.items():
        normalised.setdefault(key, value)
    return normalised


def _as_bool(value, default=None):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "keep", "kept"}
    return bool(value)


def _norm_relation(value: str | None) -> tuple[str, str | None]:
    if not value:
        return "asserts", None
    text = str(value).strip()
    low = text.lower()
    for relation in RELATION_TYPES:
        if low == relation:
            return relation, None
    mapped = ngrammar.RelationMatcher(VOCAB).find(" " + low + " ")
    if mapped[0]:
        return mapped[0]["type"], f"mapped from {text!r}"
    return "asserts", f"unknown relation {text!r} mapped to 'asserts'"


# --------------------------------------------------------------------------- #
# stage 2: build assertions
# --------------------------------------------------------------------------- #
def _evidence_for(corpus: dict, sid: str) -> dict | None:
    for sentence in corpus.get("sentences") or []:
        if sentence.get("sid") == sid:
            return sentence
    return None


def _block_by_locator(corpus: dict, locator_base: str) -> dict | None:
    for block in corpus.get("blocks") or []:
        if block.get("locator_base") == locator_base:
            return block
    return None


def _split_locator(locator: str) -> tuple[str, int | None, int | None]:
    match = re.match(r"^(p\d+:b\d+)(?::c(\d+)-(\d+))?$", (locator or "").strip())
    if not match:
        return "", None, None
    start = int(match.group(2)) if match.group(2) is not None else None
    end = int(match.group(3)) if match.group(3) is not None else None
    return match.group(1), start, end


def _verified_evidence(corpus: dict, block: dict, quote: str, locator: str, minimality: str,
                       quote_type: str = "direct", sid: str | None = None) -> dict:
    return {
        "quote": quote,
        "locator": locator,
        "quote_sha256": nlib.sha256_text(quote),
        "verbatim_verified": bool(quote) and quote in (block.get("text") or ""),
        "quote_type": quote_type,
        "minimality": minimality,
        "source_sentence_id": sid,
    }


def _short_source(source: dict) -> dict:
    identifier = source.get("identifier")
    return {
        "file": source.get("file"),
        "sha256": source.get("sha256"),
        "pages": source.get("pages"),
        "title": source.get("title"),
        "authors": source.get("authors") or [],
        "year": source.get("year"),
        "venue": source.get("venue"),
        "identifier": identifier,
        "extraction_method": source.get("extraction_method") or {},
        "locator_convention": LOCATOR_CONVENTION,
    }


def _confidence(claim_verbatim: bool, qualifiers: dict, checks: list[dict], sro_complete: bool,
                numbers_ok: bool) -> dict:
    score = 0.55
    signals = []
    if claim_verbatim:
        score += 0.15
        signals.append("claim_is_verbatim_slice")
    if sro_complete:
        score += 0.1
        signals.append("subject_and_object_drafted")
    if numbers_ok:
        score += 0.05
        signals.append("numbers_match_evidence")
    if qualifiers:
        score += 0.05
        signals.append("scope_qualifiers_present")
    for check in checks:
        if check["severity"] == "high":
            score -= 0.12
            signals.append(f"-{check['code']}")
        elif check["severity"] == "medium":
            score -= 0.05
    score = max(0.15, min(0.95, score))
    return {"score": round(score, 2), "basis": _basis_text(claim_verbatim, checks, qualifiers),
            "signals": signals}


def _basis_text(claim_verbatim: bool, checks: list[dict], qualifiers: dict) -> str:
    parts = []
    parts.append("evidence span is a verbatim slice of the source block" if claim_verbatim
                 else "claim is a rewrite; evidence span is still verbatim")
    if qualifiers:
        parts.append("scope carried by qualifiers: " + ", ".join(sorted(qualifiers)))
    if checks:
        parts.append("open labels: " + ", ".join(sorted({c["code"] for c in checks})))
    return "; ".join(parts)


def _build_assertion(corpus: dict, block: dict, sentence: dict | None, claim: str,
                     sro: dict, qualifiers: dict, source: dict, *, claim_span: dict | None,
                     inherited_evidence: bool, decision: dict | None, cid: str) -> dict:
    block_text = block.get("text") or ""
    claim_verbatim = claim in block_text
    sentence_text = (sentence or {}).get("text") or ""
    sentence_locator = (sentence or {}).get("locator") or block.get("locator_base")
    claim_locator = (claim_span or {}).get("locator") or sentence_locator
    outside = [value for value in qualifiers.values() if isinstance(value, str) and value not in claim]

    minimality = "clause"
    clause_is_sufficient = claim_verbatim and not inherited_evidence and not outside and bool(claim_span)
    if clause_is_sufficient:
        minimality, quote, locator = "clause", claim, claim_locator
    else:
        minimality = "sentence"
        quote = sentence_text or claim
        locator = sentence_locator if sentence_text else claim_locator
    if not quote:
        quote, locator, minimality = sentence_text, sentence_locator, "sentence"
    quote_type = "direct"
    if block.get("kind") == "caption":
        quote_type = "caption"
    elif block.get("kind") == "table":
        quote_type = "table"
    evidence = [_verified_evidence(corpus, block, quote, locator, minimality,
                                   quote_type, (sentence or {}).get("sid"))]
    if evidence[0]["quote"] != sentence_text and sentence_text:
        evidence[0]["sentence_quote"] = sentence_text
        evidence[0]["sentence_locator"] = sentence_locator

    checks: list[dict] = ngrammar.text_checks(claim, sro, qualifiers, sentence_text,
                                              ngrammar.governing_prefix(sentence_text, claim))
    if not claim_verbatim:
        checks.append({"code": "claim_paraphrased", "severity": "medium",
                       "detail": "assertion text is a rewrite of the source clause"})
    claim_numbers = set(ngrammar.norm_numbers(claim))
    evidence_numbers = set(ngrammar.norm_numbers(quote + " " + block_text))
    missing = sorted(number for number in claim_numbers if number not in evidence_numbers)
    if missing:
        checks.append({"code": "numeric_not_in_evidence", "severity": "high",
                       "detail": f"numbers not present in the evidence block: {missing}"})
    if block.get("kind") == "caption":
        checks.append({"code": "evidence_from_caption", "severity": "medium",
                       "detail": "evidence is a caption; underlying numbers live in the chart"})
    if block.get("kind") == "table":
        checks.append({"code": "evidence_in_table", "severity": "medium",
                       "detail": "evidence is a table block; column order may be mangled"})
    unresolved = source.get("unresolved_fields") or []
    core_unresolved = [field for field in unresolved if field in ("title", "authors", "year", "identifier")]
    if core_unresolved:
        checks.append({"code": "source_metadata_incomplete", "severity": "low",
                       "detail": "not found in the material: " + ", ".join(core_unresolved)})

    relation, mapping_note = _norm_relation(sro.get("relation"))
    if mapping_note:
        checks.append({"code": "sro_incomplete", "severity": "low", "detail": mapping_note})
    subject_text = sro.get("subject")
    object_text = sro.get("object")
    if not subject_text or not object_text:
        checks.append({"code": "sro_incomplete", "severity": "medium",
                       "detail": "subject/object could not be determined from the sentence"})

    numbers_ok = not missing
    sro_complete = bool(subject_text and object_text)
    # A reviewer-supplied subject/object must be readable in the evidence; otherwise the
    # assertion would look verified while asserting something the source never says.
    reviewer_sro = "reviewer_or_model" in (sro.get("subject_type_source"), sro.get("object_type_source"))
    quote_norm = re.sub(r"\s+", " ", (quote + " " + sentence_text).lower())
    ungrounded = []
    if reviewer_sro:
        for label, value in (("subject", subject_text), ("object", object_text)):
            if not isinstance(value, str) or not value.strip():
                continue
            if value.strip().lower() in {"this study", "the authors' study"}:
                continue  # documented normalisation of a reporting "we"
            if value.strip().lower() not in quote_norm:
                ungrounded.append(label)
    if ungrounded:
        checks.append({"code": "sro_ungrounded", "severity": "high",
                       "detail": "not found in the evidence quote: " + ", ".join(ungrounded)})
    confidence = _confidence(claim_verbatim, qualifiers, checks, sro_complete, numbers_ok)
    if decision and isinstance(decision.get("confidence"), (int, float)) \
            and math.isfinite(float(decision["confidence"])):
        confidence["score"] = round(max(0.0, min(1.0, float(decision["confidence"]))), 2)
        confidence["basis"] = str(decision.get("basis") or confidence["basis"])
    elif decision and decision.get("basis"):
        confidence["basis"] = str(decision["basis"])

    verification = "verified"
    if not claim_verbatim or not numbers_ok:
        verification = "partially_verified" if claim_verbatim or numbers_ok else "unverified"
    if not sro_complete or evidence[0]["verbatim_verified"] is False:
        verification = "unverified" if not claim_verbatim else "partially_verified"

    modality = str(decision.get("modality") if decision and decision.get("modality")
                   else ngrammar.detect_modality(sentence_text, claim))
    if modality not in (VOCAB.get("modality") or ["fact"]):
        modality = "fact"
    polarity = ngrammar.detect_polarity(claim)

    record = {
        "assertion_id": "",
        "text": claim,
        "claim_verbatim": claim_verbatim,
        "verification_status": verification,
        "subject": {"text": subject_text, "type": sro.get("subject_type", "unknown"),
                    "type_source": sro.get("subject_type_source", "unknown")},
        "relation": {"type": relation, "surface": sro.get("relation_surface"),
                     "direction_basis": sro.get("direction_basis") or "surface order"},
        "object": {"text": object_text, "type": sro.get("object_type", "unknown"),
                   "type_source": sro.get("object_type_source", "unknown")},
        "qualifiers": qualifiers,
        "modality": modality,
        "polarity": polarity,
        "evidence": evidence,
        "source": _short_source(source),
        "confidence": confidence,
        "checks": checks,
        "lineage": {
            "candidate_id": cid or None,
            "block_locator": block.get("locator_base"),
            "section": block.get("section"),
            "section_category": block.get("section_category"),
            "curated": bool(decision),
            "evidence_minimality": minimality,
            "subject_derivation": sro.get("subject_source") or (
                sro.get("subject_normalisation") or {}).get("rule", "surface"),
        },
    }
    return record


def _nanopub(record: dict, case_id: str) -> dict:
    return {
        "assertion": {
            "subject": record["subject"]["text"],
            "relation": record["relation"]["type"],
            "object": record["object"]["text"],
            "text": record["text"],
            "qualifiers": record["qualifiers"],
        },
        "provenance": {
            "source_file": record["source"]["file"],
            "source_sha256": record["source"]["sha256"],
            "evidence_locator": record["evidence"][0]["locator"],
            "evidence_quote": record["evidence"][0]["quote"],
            "extracted_by": SKILL_NAME,
            "schema_version": SCHEMA_VERSION,
        },
        "pubinfo": {
            "case_id": case_id,
            "assertion_id": record["assertion_id"],
            "locator_convention": LOCATOR_CONVENTION,
        },
    }


def build_assertions(data: dict, decisions: dict, extras: list[dict], *,
                     max_assertions: int, allow_caption: bool = True) -> dict:
    corpus = data["corpus"]
    source = corpus.get("source") or {}
    candidates = data["candidates"].get("candidates") or []
    records: list[dict] = []
    dropped: list[dict] = []
    unresolved: list[dict] = []
    used_decisions: set[str] = set()

    for candidate in candidates:
        cid = candidate["cid"]
        decision = decisions.get(cid)
        keep_default = True
        # evidence-level failures make an assertion unusable: it is dropped deterministically
        # (no manual review required) and audited in dropped_assertions.json.
        evidence_failures = {"numeric_not_in_evidence", "claim_paraphrased", "sro_ungrounded"}
        for check in candidate.get("checks") or []:
            if check["code"] in evidence_failures:
                keep_default = False
        keep = _as_bool(decision.get("keep") if decision else None, keep_default)
        if decision and _as_bool(decision.get("drop"), False):
            keep = False
        if not allow_caption and (candidate.get("labels") or []) and "evidence_from_caption" in candidate["labels"]:
            keep = False
        if not keep:
            reason = (decision or {}).get("drop_reason") or (decision or {}).get("basis") or (
                "flagged as unsupportable by the deterministic checks" if not keep_default else "dropped by reviewer")
            dropped.append({"candidate_id": cid, "reason": str(reason)[:300],
                            "claim": candidate["claim"][:300],
                            "flags": candidate.get("labels") or []})
            continue
        if decision:
            used_decisions.add(cid)
        block = _block_by_locator(corpus, candidate["claim_span"]["locator"].split(":c")[0])
        if block is None:
            unresolved.append({"candidate_id": cid, "reason": "block not found in corpus"})
            continue
        sentence = _evidence_for(corpus, candidate["sid"])
        decided_text = str(decision.get("text")).strip() if decision and decision.get("text") else ""
        claim = decided_text or candidate["claim"]
        span = candidate.get("claim_span")
        if decided_text and decided_text != candidate["claim"]:
            # the reviewer rewrote the claim: re-anchor it instead of reusing the old span
            block_text = block.get("text") or ""
            offset = block_text.find(decided_text)
            if offset >= 0:
                span = {"start": offset, "end": offset + len(decided_text),
                        "locator": f"{block['locator_base']}:c{offset}-{offset + len(decided_text)}"}
            else:
                span = None
                unresolved.append({"candidate_id": cid,
                                   "reason": "decision text is not verbatim in its block; evidence widened to the sentence",
                                   "text": decided_text[:200]})
        sro = dict(candidate.get("sro") or {})
        if decision:
            if decision.get("subject"):
                sro["subject"] = str(decision["subject"]).strip()
                sro["subject_type_source"] = "reviewer_or_model"
            if decision.get("object"):
                sro["object"] = str(decision["object"]).strip()
                sro["object_type_source"] = "reviewer_or_model"
            if decision.get("relation"):
                sro["relation"] = str(decision["relation"]).strip()
        qualifiers = dict(candidate.get("qualifiers") or {})
        if decision and isinstance(decision.get("qualifiers"), dict):
            for key, value in decision["qualifiers"].items():
                if value is None:
                    continue
                if isinstance(value, float) and not math.isfinite(value):
                    unresolved.append({"candidate_id": cid, "reason": f"non-finite qualifier {key} ignored"})
                    continue
                qualifiers[str(key)] = value
        record = _build_assertion(
            corpus, block, sentence, claim, sro, qualifiers, source,
            claim_span=span,
            inherited_evidence=bool(candidate.get("evidence_scope") == "sentence") or span is None,
            decision=decision, cid=cid,
        )
        record["lineage"]["draft_claim"] = candidate["claim"]
        records.append(record)

    # assertions the model added from raw evidence ids
    for extra in extras:
        sid = _first_evidence_id(extra.get("evidence"))
        sentence = _evidence_for(corpus, sid) if sid else None
        if not sentence:
            unresolved.append({"evidence": extra.get("evidence"), "reason": "evidence id not found in corpus"})
            continue
        block = _block_by_locator(corpus, sentence["locator"].split(":c")[0])
        if block is None:
            unresolved.append({"evidence": sid, "reason": "block not found"})
            continue
        claim = str(extra.get("text") or "").strip()
        if not claim:
            unresolved.append({"evidence": sid, "reason": "added assertion has no text"})
            continue
        if claim not in (block.get("text") or ""):
            unresolved.append({"evidence": sid, "reason": "added assertion text is not verbatim in its block",
                               "text": claim[:200]})
            continue
        drafted = ngrammar.draft_sro(claim, ngrammar.RelationMatcher(VOCAB), VOCAB)
        sro = {
            "subject": str(extra.get("subject") or "").strip() or drafted.get("subject"),
            "relation": str(extra.get("relation") or drafted.get("relation") or "asserts"),
            "object": str(extra.get("object") or "").strip() or drafted.get("object"),
            "subject_type": drafted.get("subject_type", "unknown"),
            "object_type": drafted.get("object_type", "unknown"),
            "subject_type_source": drafted.get("subject_type_source", "vocab:relation_role"),
            "object_type_source": drafted.get("object_type_source", "vocab:relation_role"),
            "relation_surface": drafted.get("relation_surface"),
            "voice": drafted.get("voice", "active"),
            "direction_basis": drafted.get("direction_basis") or "surface order",
            "subject_source": "reviewer_or_model" if extra.get("subject") else drafted.get("subject_source", "surface"),
        }
        record = _build_assertion(
            corpus, block, sentence, claim, sro,
            extra.get("qualifiers") if isinstance(extra.get("qualifiers"), dict) else {},
            source, claim_span={"locator": sentence["locator"]},
            inherited_evidence=True, decision=extra, cid="",
        )
        records.append(record)

    # dedupe identical final texts
    seen: dict[str, str] = {}
    deduped: list[dict] = []
    for record in records:
        key = re.sub(r"[^a-z0-9]+", " ", record["text"].lower()).strip()
        if key in seen:
            dropped.append({"candidate_id": record["lineage"].get("candidate_id"),
                            "reason": f"duplicate of {seen[key]}", "claim": record["text"][:200]})
            continue
        seen[key] = record["lineage"].get("candidate_id") or "added"
        deduped.append(record)
    truncated = 0
    if len(deduped) > max_assertions:
        truncated = len(deduped) - max_assertions
        for record in deduped[max_assertions:]:
            dropped.append({"candidate_id": record["lineage"].get("candidate_id"),
                            "reason": f"over --max-assertions ({max_assertions}); raise the flag to keep it",
                            "claim": record["text"][:200]})
        deduped = deduped[:max_assertions]
    for index, record in enumerate(deduped, start=1):
        record["assertion_id"] = f"A{index:03d}"
        record["nanopub"] = _nanopub(record, data["state"].get("case_id") or "")
    return {"assertions": deduped, "dropped": dropped, "unresolved": unresolved,
            "decisions_applied": sorted(used_decisions), "truncated": truncated}


def _first_evidence_id(value) -> str | None:
    if isinstance(value, str):
        match = re.search(r"p\d+:b\d+:s\d+", value)
        return match.group(0) if match else None
    if isinstance(value, list):
        for item in value:
            found = _first_evidence_id(item)
            if found:
                return found
    return None


# --------------------------------------------------------------------------- #
# contract mapping
# --------------------------------------------------------------------------- #
def _norm_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text).lower())


def _value_type(value) -> str:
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


def _type_compatible(value, declared: str) -> bool:
    if declared in ("unknown", "", None):
        return True
    actual = _value_type(value)
    if declared == "integer":
        return actual == "number" and float(value).is_integer()
    return actual == declared


def _nested_value(values: dict, path: str) -> tuple[bool, object]:
    """Resolve a dotted contract path: 'paper.title' -> values['paper']['title']."""
    if path in values and values[path] is not None:
        return True, values[path]
    node: object = values
    for part in path.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return False, None
    return node is not None, node


def map_contract_fields(contract_fields: list[str], values: dict) -> tuple[dict, list[dict], list[dict]]:
    """Fill contract field paths from canonical values; report every decision.

    Rules (in order): exact canonical name -> synonym -> nested lookup -> normalised
    name -> token overlap with a type-compatible canonical value.  There is deliberately
    **no type-only fallback**: putting `status` into a field named `title` would hand a
    downstream consumer a wrong value, which is worse than an honest null.
    """
    synonyms = CONTRACT_MAP.get("synonyms") or {}
    lookup: dict[str, str] = {}
    for canonical, aliases in synonyms.items():
        for alias in aliases:
            lookup[_norm_token(alias)] = canonical
    filled: dict = {}
    mapping: list[dict] = []
    missing: list[dict] = []
    used_canonical: set[str] = set()

    for path in contract_fields:
        leaf = path.split(".")[-1]
        token = _norm_token(leaf)
        declared = _declared_type(path)
        canonical = None
        value = None
        how = ""

        found, nested = _nested_value(values, path)
        if found and _type_compatible(nested, declared):
            canonical, value, how = path, nested, "nested_path"
        elif leaf in values and _type_compatible(values[leaf], declared):
            canonical, value, how = leaf, values[leaf], "exact"
        elif token in lookup and lookup[token] in values and \
                _type_compatible(values[lookup[token]], declared):
            canonical = lookup[token]
            value, how = values[canonical], "synonym"
        else:
            for candidate_key in values:
                if _norm_token(candidate_key) == token and _type_compatible(values[candidate_key], declared):
                    canonical, value, how = candidate_key, values[candidate_key], "normalised"
                    break
        if canonical is not None and not _type_compatible(value, declared):
            mapping.append({"field": path, "from": canonical, "how": how,
                            "rejected": f"declared {declared}, value is {_value_type(value)}"})
            canonical, value = None, None
        if canonical is None:
            # a contract may flatten metadata into top-level fields (title, authors, year):
            # look one level into the canonical containers before giving up
            for container_key in ("source", "paper", "coverage", "method"):
                container = values.get(container_key)
                if not isinstance(container, dict):
                    continue
                for inner_key, inner_value in container.items():
                    if _norm_token(inner_key) == token and _type_compatible(inner_value, declared) \
                            and inner_value is not None:
                        canonical, value, how = f"{container_key}.{inner_key}", inner_value, "nested_leaf"
                        break
                if canonical is not None:
                    break
        if canonical is None:
            leaf_tokens = set(re.findall(r"[a-z]+", str(leaf).lower()))
            best, best_score, best_value = None, 0.0, None
            for candidate_key, candidate_value in values.items():
                if not _type_compatible(candidate_value, declared):
                    continue
                key_tokens = set(re.findall(r"[a-z]+", candidate_key.lower()))
                if not leaf_tokens or not key_tokens:
                    continue
                overlap = len(leaf_tokens & key_tokens) / len(leaf_tokens | key_tokens)
                if overlap > best_score and overlap >= 0.5:
                    best, best_score, best_value = candidate_key, overlap, candidate_value
            if best:
                canonical, value, how = best, best_value, f"token_overlap:{best_score:.2f}"
        if canonical is not None and value is not None:
            filled[path] = value
            used_canonical.add(canonical)
            mapping.append({"field": path, "from": canonical, "how": how})
            continue
        missing.append({"field": path, "reason": "no canonical value of a compatible kind",
                        "declared_type": declared})
    return filled, mapping, missing


_DECLARED_TYPES: dict[str, str] = {}


def set_declared_types(contract) -> None:
    _DECLARED_TYPES.clear()
    for spec in contract.fields:
        _DECLARED_TYPES[spec.path] = (spec.type or "unknown").lower()


def _declared_type(path: str) -> str:
    return _DECLARED_TYPES.get(path, "unknown")


# --------------------------------------------------------------------------- #
# uncertainty detection (conflicts the script can prove, so the agent need not hunt them)
# --------------------------------------------------------------------------- #
METRIC_RE = re.compile(
    r"\b(bleu|accuracy|f1|precision|recall|auc|perplexity|wer|error\s+rate|score)\b", re.I)
VALUE_RE = re.compile(r"(?<![\w./(\[])(\d{1,3}(?:\.\d+)?|\d+\.\d+)\s*%?")
REF_PREFIX_RE = re.compile(r"(?:table|tab\.?|figure|fig\.?|section|sec\.?|row|rows|equation|eq\.?|"
                           r"appendix|wmt|version|v)\s*$", re.I)


DELTA_CONTEXT_RE = re.compile(
    r"(?:by|than|worse|better|lower|higher|improvement|improv\w*|gain\w*|drop\w*|reduc\w*|"
    r"increase\w*|decrease\w*|points?\s+(?:better|worse)?|within|up to|over|under|about|nearly)\s*$",
    re.I)
DELTA_SUFFIX_RE = re.compile(r"^\s*(?:worse|better|lower|higher|points?|times|%)\b", re.I)


def _metric_values(text: str) -> list[tuple[str, str]]:
    """(metric, value) pairs that read as a reported score, not a delta, year or reference id."""
    pairs: list[tuple[str, str]] = []
    for metric in METRIC_RE.finditer(text or ""):
        name = metric.group(1).lower()
        before = text[max(0, metric.start() - 16): metric.start()]
        after = text[metric.end(): metric.end() + 48]
        if not DELTA_SUFFIX_RE.search(after):
            for value in VALUE_RE.finditer(before):
                number = value.group(1)
                if re.fullmatch(r"(?:19|20)\d{2}", number):
                    continue
                context = before[max(0, value.start() - 14): value.start()]
                if DELTA_CONTEXT_RE.search(context) or REF_PREFIX_RE.search(context):
                    continue
                pairs.append((name, number))
        for value in VALUE_RE.finditer(after):
            number = value.group(1)
            if re.fullmatch(r"(?:19|20)\d{2}", number):
                continue
            context = after[max(0, value.start() - 14): value.start()]
            if DELTA_CONTEXT_RE.search(context) or REF_PREFIX_RE.search(context) \
                    or context.rstrip().endswith("["):
                continue
            try:
                if not (0.0 <= float(number) <= 200.0):
                    continue
            except ValueError:
                continue
            pairs.append((name, number))
    return pairs


def detect_numeric_conflicts(corpus: dict, limit: int = 4) -> list[dict]:
    """Same metric, different reported values, in different paragraphs -> a real conflict.

    The blind run had to hunt for "41.0 in the results paragraph vs 41.8 in the abstract" by
    hand, which cost most of its step budget.  This detection is deliberately narrow: the
    value must sit next to the metric and must not be a year / table id.
    """
    per_metric: dict[str, dict[str, dict]] = {}
    for sentence in corpus.get("sentences") or []:
        if sentence.get("kind") in ("table", "reference", "header_footer"):
            continue  # table cells produce column-fragmented numbers, not reported scores
        text = sentence.get("text") or ""
        for metric, number in _metric_values(text):
            per_metric.setdefault(metric, {}).setdefault(number, {
                "locator": sentence.get("locator"), "sentence": text[:200]})
    findings: list[dict] = []
    seen_signatures: set[tuple[str, ...]] = set()
    for metric, numbers in sorted(per_metric.items(), key=lambda item: (item[0] == "score", item[0])):
        if len(numbers) < 2:
            continue
        locators = {entry["locator"].split(":c")[0] for entry in numbers.values()}
        if len(locators) < 2:
            continue
        signature = tuple(sorted(numbers))
        if signature in seen_signatures:
            continue
        seen_signatures.add(signature)
        findings.append({
            "kind": "numeric_conflict",
            "detail": f"the same metric ({metric}) is reported with different values: "
                      + ", ".join(sorted(numbers, key=lambda x: float(x) if x.replace('.', '', 1).isdigit() else 0)[:6])
                      + " — keep all of them, do not average or silently pick one",
            "locations": [{"locator": entry["locator"], "quote": entry["sentence"]}
                          for entry in list(numbers.values())[:6]],
        })
        if len(findings) >= limit:
            break
    return findings


def detect_source_uncertainties(source: dict, doc: dict) -> list[dict]:
    findings: list[dict] = []
    years = source.get("year_candidates") or []
    if len(years) > 1:
        findings.append({
            "kind": "year_conflict",
            "detail": "several years appear in the material: "
                      + ", ".join(f"{item['year']} ({item['source']})" for item in years),
            "action": f"kept {source.get('year')} as the value, provenance in source.extraction_method",
        })
    authors = source.get("authors") or []
    visible = source.get("authors_seen_but_not_recorded") or []
    if authors and visible:
        findings.append({
            "kind": "author_count_mismatch",
            "detail": f"{len(visible)} further name-like token(s) were visible on page 1 but not "
                      f"recorded as authors: {', '.join(visible[:10])}",
            "action": "recorded only the names read before the affiliation marker; the rest stay unresolved",
        })
    return findings


def read_augment(paths: list[str] | None) -> tuple[list[dict], list[dict]]:
    """Reviewer-supplied uncertainties/conflicts: `--augment` files or work/uncertainties.json."""
    items: list[dict] = []
    errors: list[dict] = []
    for path in paths or []:
        try:
            payload = json.loads(open(path, "r", encoding="utf-8-sig").read())
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"file": path, "error": str(exc)[:200]})
            continue
        rows = payload.get("uncertainties") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            errors.append({"file": path, "error": "expected a list or {'uncertainties': [...]}"})
            continue
        for row in rows[:40]:
            if isinstance(row, str):
                items.append({"kind": "reviewer_supplied", "detail": row[:400]})
            elif isinstance(row, dict):
                item = {str(key): value for key, value in row.items()}
                item.setdefault("kind", "reviewer_supplied")
                items.append(item)
    return items, errors


def _flatten_uncertainty(item) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("detail") or item.get("reason") or json.dumps(item, ensure_ascii=False))
    return str(item)
def assemble(data: dict, built: dict, *, elapsed: dict, selfcheck: dict | None = None,
             augment_files: list[str] | None = None) -> dict:
    corpus = data["corpus"]
    case = data["case"]
    source = corpus.get("source") or {}
    assertions = built["assertions"]
    case_id = str(data["state"].get("case_id") or "")
    evidence_items = [item for record in assertions for item in record["evidence"]]
    labels: dict[str, int] = {}
    for record in assertions:
        for check in record["checks"]:
            labels[check["code"]] = labels.get(check["code"], 0) + 1

    coverage = {
        "focus_paragraphs": (data["candidates"].get("stats") or {}).get("focus_paragraphs", 0),
        "sentences_in_focus": (data["candidates"].get("stats") or {}).get("sentences_in_focus", 0),
        "assertions": len(assertions),
        "assertions_per_focus_paragraph": round(
            len(assertions) / max(1, (data["candidates"].get("stats") or {}).get("focus_paragraphs", 1)), 2),
        "single_clause_evidence_ratio": round(
            sum(1 for item in evidence_items if item["minimality"] == "clause") / max(1, len(evidence_items)), 3),
        "verbatim_claim_ratio": round(
            sum(1 for record in assertions if record["claim_verbatim"]) / max(1, len(assertions)), 3),
        "verified_evidence_ratio": round(
            sum(1 for item in evidence_items if item.get("verbatim_verified")) / max(1, len(evidence_items)), 3),
        "pages": len(corpus.get("pages") or []),
        "characters": corpus.get("total_chars", 0),
    }
    uncertainties: list[dict] = []
    if corpus.get("text_layer") != "present":
        uncertainties.append({"kind": "material", "detail": "no extractable text layer in the material",
                              "action": "reported instead of guessed"})
    for field in source.get("unresolved_fields") or []:
        uncertainties.append({"kind": "source_metadata", "field": field,
                              "detail": "not present in the material or case.json; left null"})
    for item in built["unresolved"]:
        uncertainties.append({"kind": "assertion", "detail": item})
    for warning in corpus.get("warnings") or []:
        uncertainties.append({"kind": "extraction", "detail": warning})
    # conflicts the script can prove, so nobody has to hunt for them by hand
    material = corpus.get("material") or {}
    detected = detect_numeric_conflicts(corpus) + detect_source_uncertainties(source, material)
    uncertainties.extend(detected)
    # a compact, honest summary of the advisory labels carried by the kept assertions
    label_counts = _labels(assertions)
    if label_counts:
        uncertainties.append({
            "kind": "quality_labels",
            "detail": "advisory labels on kept assertions (they do not block delivery): "
                      + ", ".join(f"{code}×{count}" for code, count in sorted(label_counts.items())),
            "action": "review only the ones that matter for your use; no per-assertion review is required",
        })
    # reviewer/model supplied uncertainties (--augment files, or work/uncertainties.json)
    augment_default = os.path.join(data.get("state", {}).get("work") or "", "uncertainties.json")
    augment_paths = list(augment_files or [])
    if os.path.isfile(augment_default) and not augment_paths:
        augment_paths = [augment_default]
    supplied, augment_errors = read_augment(augment_paths)
    uncertainties.extend(supplied)
    coverage["reviewer_uncertainties"] = len(supplied)
    coverage["detected_conflicts"] = len(detected)
    for error in augment_errors:
        uncertainties.append({"kind": "augment_error", "detail": error})

    limitations = [
        "page/block/character locators refer to the text after normalisation "
        f"({corpus.get('normalisation')}); copy a quote from that normalised text, not from the PDF viewer",
        "figure and table interiors are not read; only caption text that survives extraction can be quoted",
        "relation and entity types are drafted by rules and should be reviewed when the assertion matters",
        "papers whose layout defeats reading-order detection keep page order in the locator; block numbers may then differ from visual order",
    ]

    degradations = []
    if corpus.get("text_layer") == "unreadable":
        degradations.append({"field": "assertions",
                             "reason": "no available PDF backend could read the material: "
                                       + "; ".join((corpus.get("backend_errors") or [])[:6])})
    elif corpus.get("text_layer") != "present":
        reason = "no text layer to extract evidence from"
        if (corpus.get("material") or {}).get("material_kind") == "pdf":
            reason += (" (backend opened the PDF but found no decodable text: scanned image, "
                       "outlined text, or a font encoding without a Unicode mapping)")
        degradations.append({"field": "assertions", "reason": reason})
    if not assertions:
        degradations.append({"field": "assertions", "reason": "no assertion passed the evidence checks"})
    degradations.extend({"field": item["field"], "reason": item["reason"]} for item in built.get("missing_fields", []))
    if built.get("parse_errors"):
        degradations.append({"field": "assertions",
                             "reason": f"{len(built['parse_errors'])} decision line(s) could not be parsed"})
    if built.get("truncated"):
        # a deliberate cap, not a failure: omitted assertions stay audited in
        # dropped_assertions.json and in coverage.truncated
        coverage["truncated"] = built["truncated"]
    if corpus.get("text_layer") == "present" and corpus.get("has_geometry") is False and \
            (corpus.get("material") or {}).get("material_kind") == "pdf":
        degradations.append({"field": "assertions",
                             "reason": "no layout geometry from the PDF backend: reading order and section "
                                       "detection are approximate (layout_structure_unavailable)"})

    # validation feeds the status: "complete" must mean "checked and clean", not "no note attached"
    validation = built.get("validation") or {}
    evidence_report = built.get("evidence") or {}
    if validation and not validation.get("ok", True):
        degradations.append({"field": "assertions",
                             "reason": f"{validation.get('violation_count', 0)} record(s) failed schema validation"})
    hit_rate = evidence_report.get("locator_hit_rate")
    if evidence_report.get("evidence_items") and hit_rate is not None and hit_rate < 1.0:
        degradations.append({"field": "assertions",
                             "reason": f"evidence locator re-check failed for "
                                       f"{evidence_report['evidence_items'] - int(evidence_report.get('locator_hits', 0))} span(s)"})
    if source.get("unresolved_fields") and \
            any(field in ("title", "authors") for field in source["unresolved_fields"]):
        degradations.append({"field": "sources",
                             "reason": "core source metadata missing: "
                                       + ", ".join(f for f in source["unresolved_fields"] if f in ("title", "authors"))})

    status = "complete"
    if corpus.get("text_layer") != "present" or not assertions:
        status = "failed" if not assertions else "partial"
    elif degradations:
        status = "partial"

    values = {
        "case_id": case_id,
        "assertions": assertions,
        "assertion_count": len(assertions),
        "sources": [source] if source else [],
        "source": source or None,
        "paper": source or None,
        "evidence": evidence_items,
        "status": status,
        "uncertainties": uncertainties,
        "limitations": limitations,
        "degradations": degradations,
        "coverage": coverage,
        "method": {
            "name": SKILL_NAME,
            "version": SCHEMA_VERSION,
            "backend": corpus.get("backend"),
            "text_normalisation": corpus.get("normalisation"),
            "locator_convention": LOCATOR_CONVENTION,
            "focus_selection": "section tier (results/analysis/conclusion first) then claim-marker density",
            "claim_splitting": "verbatim clause spans; finite clauses kept, participles inherit the previous subject",
            "evidence_policy": "evidence must be a verbatim slice of the extracted block; unlocatable candidates are dropped",
            "vocab_version": (data["candidates"].get("vocab_version") or VOCAB.get("version")),
            "curated_decisions": bool(built.get("decisions_applied")),
            "selfcheck": selfcheck or {},
        },
        "checks_summary": labels,
        "notes": (data["candidates"].get("notes") or []) + [
            f"dropped candidates: {len(built.get('dropped') or [])}",
        ],
        "schema_version": SCHEMA_VERSION,
    }
    return {"values": values, "status": status, "degradations": degradations}


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def _default_paths(args) -> tuple[str, str, str]:
    case_path = nlib.find_case_file(args.case)
    if not case_path:
        raise SystemExit("no case.json found; pass --case /input/case.json")
    work = args.work or "/app/work"
    out = args.out or "/app/output"
    return case_path, work, out


def cmd_probe(args) -> int:
    report = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "cwd": os.getcwd(),
        "case_candidates": [path for path in ("/input/case.json", "case.json", "input/case.json")
                            if os.path.exists(path)],
        "input_dir": sorted(os.listdir("/input"))[:20] if os.path.isdir("/input") else None,
        "work_dir_writable": _writable(args.work or "/app/work"),
        "out_dir_writable": _writable(args.out or "/app/output"),
        "pdf_backends": _probe_backends(),
        "scripts": sorted(name for name in os.listdir(HERE) if name.endswith((".py", ".json"))),
    }
    _write(os.path.join(args.work or "/app/work", "probe.json"), report)
    log(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_probe")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def _probe_backends() -> dict:
    result = {}
    for name, module in (("pymupdf", "fitz"), ("pdfplumber", "pdfplumber"),
                         ("pypdf", "pypdf"), ("pdfminer", "pdfminer")):
        try:
            __import__(module)
            result[name] = True
        except Exception:  # noqa: BLE001 - probing is the point
            result[name] = False
    import shutil as _shutil
    result["pdftotext"] = bool(_shutil.which("pdftotext"))
    import importlib.util as _ilu
    result["tesseract"] = bool(_shutil.which("tesseract")) or _ilu.find_spec("pytesseract") is not None
    return result


def cmd_extract(args) -> int:
    case_path, work, _out = _default_paths(args)
    stage_extract(case_path, work, args.max_paragraphs, args.max_candidates)
    return 0


def cmd_all(args) -> int:
    case_path, work, out = _default_paths(args)
    data = stage_extract(case_path, work, args.max_paragraphs, args.max_candidates)
    return _finalise(data, work, out, args)


def cmd_finalize(args) -> int:
    case_path, work, out = _default_paths(args)
    data = _load_stage(case_path, work, args)
    return _finalise(data, work, out, args)


def _load_stage(case_path: str, work: str, args) -> dict:
    corpus_path = os.path.join(work, "corpus.json")
    candidates_path = os.path.join(work, "candidates.json")
    state_path = os.path.join(work, "state.json")
    if not (os.path.exists(corpus_path) and os.path.exists(candidates_path)):
        log("[finalize] no extraction artefacts found; running extract first")
        return stage_extract(case_path, work, args.max_paragraphs, args.max_candidates, quiet=True)
    with open(corpus_path, "r", encoding="utf-8") as fh:
        corpus = json.load(fh)
    with open(candidates_path, "r", encoding="utf-8") as fh:
        candidates = json.load(fh)
    case, case_warnings = nlib.load_case(case_path)
    state = {}
    if os.path.exists(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
        except json.JSONDecodeError:
            state = {}
    state.setdefault("case_id", str(case.get("case_id") or case.get("id") or ""))
    state.setdefault("case_path", os.path.abspath(case_path))
    state.setdefault("work", os.path.abspath(work))
    corpus.setdefault("warnings", [])
    corpus["warnings"] = list(dict.fromkeys(corpus["warnings"] + case_warnings))
    return {"case": case, "corpus": corpus, "candidates": candidates, "state": state,
            "case_warnings": case_warnings}


def _finalise(data: dict, work: str, out: str, args) -> int:
    started = time.time()
    os.makedirs(out, exist_ok=True)
    decisions, parse_errors, extras = parse_decisions(os.path.join(work, "decisions.jsonl"))
    built = build_assertions(data, decisions, extras, max_assertions=args.max_assertions,
                             allow_caption=not args.exclude_captions)
    built["parse_errors"] = parse_errors
    if parse_errors:
        log(f"[finalize] warning: {len(parse_errors)} decision line(s) unparsed (kept the drafts)")

    contract = ckit.normalize_contract(data["case"])
    set_declared_types(contract)

    # validation runs before assembly, because the status depends on it
    built["validation"] = _validate_records(built["assertions"])
    built["evidence"] = _evidence_report(built["assertions"], data["corpus"])

    # 1. first pass: canonical values (no degradations yet)
    draft = assemble(data, built, elapsed={"total_seconds": 0.0}, augment_files=args.augment)
    filled, mapping, missing = map_contract_fields([spec.path for spec in contract.fields], draft["values"])
    built["missing_fields"] = missing

    # 2. second pass: degradations now know about the unfillable contract fields
    values = assemble(data, built, elapsed={"total_seconds": round(time.time() - started, 2)},
                      augment_files=args.augment)
    canonical = values["values"]

    # 3. result.json = contract fields (declared names) + canonical record + submission_meta
    result = ckit.build_result(
        data["case"],
        {**filled, **canonical},
        status=values["status"],
        sources=[canonical["source"]] if canonical.get("source") else [],
        degradations=values["degradations"],
        run={
            "skill": SKILL_NAME,
            "schema_version": SCHEMA_VERSION,
            "extract_seconds": data["state"].get("extract_seconds"),
            "finalize_seconds": round(time.time() - started, 2),
            "curated_decisions": built["decisions_applied"],
            "dropped": len(built["dropped"]),
            "unresolved": len(built["unresolved"]),
        },
    )
    # ckit keeps only contract fields + submission_meta; add the full canonical record.
    # If the contract forbids additional properties, the canonical record goes under
    # submission_meta.canonical instead of the top level.
    if contract.strict:
        ckit_meta = result.setdefault(ckit.META_KEY, {})
        ckit_meta["canonical"] = {key: value for key, value in canonical.items() if key not in result}
    else:
        for key, value in canonical.items():
            result.setdefault(key, value)
    # nested views for dotted contract paths, without overwriting a real field
    for path in list(filled):
        if "." in path:
            head, _, tail = path.rpartition(".")
            node = result.get(head)
            if isinstance(node, dict):
                node.setdefault(tail, filled[path])
            elif head not in result:
                result[head] = {tail: filled[path]}
    meta = result.get(ckit.META_KEY) or {}
    meta["contract_mapping"] = mapping
    meta["contract_missing"] = missing
    meta["contract_shape"] = contract.raw_shape
    meta["contract_fields"] = [spec.path for spec in contract.fields]
    meta["status"] = values["status"]
    meta["case_id"] = data["state"].get("case_id") or meta.get("case_id") or ""
    meta["case_id_source"] = data["state"].get("case_id_source") or "case.json"
    meta["text_layer"] = data["corpus"].get("text_layer")
    meta["backend"] = data["corpus"].get("backend")
    meta["locator_convention"] = LOCATOR_CONVENTION
    meta["assertion_ids"] = [record["assertion_id"] for record in built["assertions"]]
    result[ckit.META_KEY] = meta
    if not result.get("case_id"):
        result["case_id"] = data["state"].get("case_id") or ""

    schema_report = built["validation"]
    evidence_report = built["evidence"]
    ckit_report = ckit.validate_result(result, data["case"])
    evidence_ok = (not evidence_report.get("evidence_items")) or evidence_report.get("locator_hit_rate") == 1.0
    report = {
        "ok": bool(ckit_report["ok"] and schema_report["ok"] and evidence_ok and not missing),
        "generated_at": _now(),
        "case_id": data["state"].get("case_id"),
        "status": values["status"],
        "contract": {
            "shape": contract.raw_shape,
            "strict": contract.strict,
            "fields": [spec.path for spec in contract.fields],
            "filled": len(filled),
            "missing": missing,
            "mapping": mapping,
            "warnings": contract.warnings,
        },
        "ckit_validation": ckit_report,
        "schema_validation": schema_report,
        "counts": {
            "assertions": len(built["assertions"]),
            "evidence_items": sum(len(record["evidence"]) for record in built["assertions"]),
            "dropped": len(built["dropped"]),
            "unresolved": len(built["unresolved"]),
            "decisions_applied": len(built["decisions_applied"]),
            "parse_errors": len(parse_errors),
            "truncated": built.get("truncated", 0),
        },
        "evidence_checks": evidence_report,
        "checks_summary": _labels(built["assertions"]),
    }

    _write(os.path.join(out, "result.json"), result)
    nlib.emit_jsonl(os.path.join(out, "assertions.jsonl"), built["assertions"])
    _write(os.path.join(out, "sources.json"), {
        "source": values["values"].get("source"),
        "extra_materials": data["corpus"].get("extra_materials") or [],
        "locator_convention": LOCATOR_CONVENTION,
    })
    _write(os.path.join(out, "validation_report.json"), report)
    _write(os.path.join(out, "dropped_assertions.json"), {
        "dropped": built["dropped"],
        "unresolved": built["unresolved"],
        "omitted_candidates": [
            {"reason": item.get("reason"), "sid": item.get("sid"), "text": item.get("text")}
            for item in (data["candidates"].get("dropped") or [])[:120]
        ],
        "parse_errors": parse_errors,
        "note": "assertion-level drops and the candidate-level omissions are both listed here; "
                "nothing rejected by an evidence check is written into result.json",
    })
    if not args.no_jsonld:
        _write(os.path.join(out, "nanopublications.jsonld"), _jsonld(built["assertions"], data["state"]))
    _write_text(os.path.join(out, "README.md"), _out_readme(data, built, report))
    log(f"[finalize] status={values['status']} assertions={len(built['assertions'])} "
        f"evidence={report['counts']['evidence_items']} dropped={len(built['dropped'])} "
        f"contract={len(filled)}/{len(contract.fields)} "
        f"evidence_hit_rate={evidence_report.get('locator_hit_rate')} ok={report['ok']}")
    if not report["ok"]:
        for violation in (ckit_report.get("violations") or [])[:5]:
            log(f"[finalize] ckit violation: {violation}")
        for violation in (schema_report.get("violations") or [])[:5]:
            log(f"[finalize] schema violation: {violation['path']} {violation['message']}")
        for problem in (evidence_report.get("problems") or [])[:5]:
            log(f"[finalize] evidence problem: {problem}")
        if missing:
            log(f"[finalize] contract fields left null: {[item['field'] for item in missing]}")
    log(f"[finalize] wrote {os.path.abspath(out)}/result.json and {4 if not args.no_jsonld else 3} sibling artefacts")
    return 0 if report["ok"] else 1


def _labels(assertions: list[dict]) -> dict:
    labels: dict[str, int] = {}
    for record in assertions:
        for check in record.get("checks") or []:
            labels[check["code"]] = labels.get(check["code"], 0) + 1
    return labels


def _validate_records(assertions: list[dict]) -> dict:
    if not SCHEMA:
        return {"ok": False, "violations": [{"path": "$", "message": "schema.json missing"}]}
    violations: list[dict] = []
    for record in assertions:
        for error in nschema.validate(record, SCHEMA):
            if error["keyword"] == "unknownKeyword":
                continue
            error = dict(error)
            error["path"] = f'{record.get("assertion_id", "?")}{error["path"][1:]}'
            violations.append(error)
    allowed = set((VOCAB.get("check_codes") or {}).keys())
    unknown_codes = sorted({check["code"] for record in assertions for check in record["checks"]}
                           - allowed)
    return {"ok": not violations, "violations": violations[:20], "violation_count": len(violations),
            "unknown_check_codes": unknown_codes}


def _evidence_report(assertions: list[dict], corpus: dict) -> dict:
    blocks = {block["locator_base"]: block for block in corpus.get("blocks") or []}
    verified = 0
    total = 0
    problems: list[dict] = []
    for record in assertions:
        for item in record["evidence"]:
            total += 1
            base, start, end = _split_locator(item["locator"])
            block = blocks.get(base)
            ok = False
            if block and isinstance(start, int) and isinstance(end, int):
                ok = block["text"][start:end].strip() == item["quote"].strip()
            if ok:
                verified += 1
            else:
                problems.append({"assertion_id": record["assertion_id"], "locator": item["locator"],
                                 "reason": "quote does not match the recorded character span"})
    return {"evidence_items": total, "locator_hits": verified,
            "locator_hit_rate": round(verified / total, 3) if total else 0.0,
            "problems": problems[:10]}


def _jsonld(assertions: list[dict], state: dict) -> dict:
    graph = []
    for record in assertions:
        graph.append({
            "@id": f'urn:pa09:{state.get("case_id") or "case"}:{record["assertion_id"]}',
            "@type": "nanopub:Assertion",
            "text": record["text"],
            "subject": record["subject"]["text"],
            "relation": record["relation"]["type"],
            "object": record["object"]["text"],
            "qualifiers": record["qualifiers"],
            "evidence": [{"locator": item["locator"], "quote": item["quote"],
                          "sha256": item["quote_sha256"]} for item in record["evidence"]],
            "source": {"file": record["source"]["file"], "sha256": record["source"]["sha256"],
                       "title": record["source"]["title"], "year": record["source"]["year"]},
            "confidence": record["confidence"]["score"],
        })
    return {
        "@context": {
            "nanopub": "http://purl.org/nanopub/temp/",
            "text": "http://purl.org/nanopub/temp/hasText",
            "evidence": "http://purl.org/nanopub/temp/evidence",
            "locator": "http://purl.org/nanopub/temp/locator",
            "source": "http://purl.org/nanopub/temp/source",
        },
        "@graph": graph,
    }


def _out_readme(data: dict, built: dict, report: dict) -> str:
    corpus = data["corpus"]
    source = corpus.get("source") or {}
    labels = _labels(built["assertions"])
    lines = [
        "# pa09 Nanopublication — run record",
        "",
        f"- case_id: `{data['state'].get('case_id') or '(absent)'}`",
        f"- status: **{report['status']}**",
        f"- material: `{source.get('file')}` sha256 `{str(source.get('sha256'))[:16]}…`"
        f" ({source.get('pages')} pages, {(corpus.get('material') or {}).get('material_kind')})",
        f"- extraction backend: `{corpus.get('backend')}` · text layer: `{corpus.get('text_layer')}`",
        f"- assertions: {report['counts']['assertions']} · evidence items: {report['counts']['evidence_items']}"
        f" · dropped candidates: {report['counts']['dropped']}",
        f"- contract fields filled: {report['contract']['filled']}/{len(report['contract']['fields'])}",
        f"- self-check: {'PASS' if report['ok'] else 'FAIL'}",
        "",
        "## Files",
        "- `result.json` — contract-shaped result (declared fields + `submission_meta`)",
        "- `assertions.jsonl` — one full assertion record per line",
        "- `sources.json` — source metadata with the extraction method of every field",
        "- `validation_report.json` — contract coverage, schema check, evidence-location check",
        "- `dropped_assertions.json` — candidates rejected and why (audit trail)",
    ]
    if not labels:
        lines.append("- no quality labels were raised")
    else:
        lines.append("")
        lines.append("## Open labels (review before trusting an assertion)")
        for code, count in sorted(labels.items()):
            lines.append(f"- `{code}` × {count}")
    lines.extend([
        "",
        "## Limits of this run",
        f"- locators refer to normalised text ({corpus.get('normalisation')})",
        "- figure/table interiors are not read; captions are quoted only when they carry the number",
        "- assertions whose evidence could not be located verbatim were dropped, not paraphrased",
        "",
        "## Reproduce",
        "```",
        "python3 scripts/nano.py all     --case /input/case.json --work /app/work --out /app/output",
        "python3 scripts/nano.py finalize --case /input/case.json --work /app/work --out /app/output",
        "```",
    ])
    return "\n".join(lines) + "\n"


def cmd_selfcheck(args) -> int:
    case_path, work, out = _default_paths(args)
    result_path = os.path.join(out, "result.json")
    if not os.path.exists(result_path):
        log(f"[selfcheck] {result_path} missing")
        return 2
    with open(result_path, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    case, _warnings = nlib.load_case(case_path)
    corpus_path = os.path.join(work, "corpus.json")
    assertions_path = os.path.join(out, "assertions.jsonl")
    assertions = []
    if os.path.exists(assertions_path):
        with open(assertions_path, "r", encoding="utf-8") as fh:
            assertions = [json.loads(line) for line in fh if line.strip()]
    contract = ckit.normalize_contract(case)
    set_declared_types(contract)
    checks: dict = {}
    checks["contract"] = ckit.validate_result(result, case)
    checks["schema"] = _validate_records(assertions)
    if os.path.exists(corpus_path):
        with open(corpus_path, "r", encoding="utf-8") as fh:
            corpus = json.load(fh)
        checks["evidence"] = _evidence_report(assertions, corpus)
    else:
        checks["evidence"] = {"warning": "corpus.json not found; locator re-check skipped"}
    declared = [spec.path for spec in contract.fields]
    present = [path for path in declared if path in result and result[path] is not None]
    checks["coverage"] = {"declared": len(declared), "present": len(present),
                          "missing": [path for path in declared if path not in present]}
    ok = checks["contract"]["ok"] and checks["schema"]["ok"] and \
        checks.get("evidence", {}).get("locator_hit_rate", 1.0) >= 0.999 and not checks["coverage"]["missing"]
    _write(os.path.join(out, "selfcheck.json"), {"ok": ok, "checks": checks})
    log(f"[selfcheck] ok={ok} contract_fields={len(present)}/{len(declared)} "
        f"schema_violations={checks['schema'].get('violation_count', 0)} "
        f"evidence_hit_rate={checks.get('evidence', {}).get('locator_hit_rate')}")
    return 0 if ok else 1


# --------------------------------------------------------------------------- #
# argument parsing
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nano.py",
        description="Decompose a research paper into atomic, evidence-bound assertions.",
    )
    parser.add_argument("command", choices=["probe", "extract", "prep", "all", "finalize", "selfcheck"],
                        help="extract|all|finalize|selfcheck|probe")
    parser.add_argument("--case", default=None, help="path to case.json (default: auto-detect /input/case.json)")
    parser.add_argument("--work", default=None, help="working directory (default: /app/work)")
    parser.add_argument("--out", default=None, help="output directory (default: /app/output)")
    parser.add_argument("--max-paragraphs", type=int, default=24, help="focus paragraphs to mine")
    parser.add_argument("--max-candidates", type=int, default=64, help="candidate assertions to draft")
    parser.add_argument("--max-assertions", type=int, default=36, help="assertions written to result.json")
    parser.add_argument("--exclude-captions", action="store_true",
                        help="drop candidates whose evidence is only a figure/table caption")
    parser.add_argument("--no-jsonld", action="store_true", help="skip the JSON-LD projection")
    parser.add_argument("--augment", action="append", default=None, metavar="FILE",
                        help="JSON file with reviewer-supplied uncertainties/conflicts "
                             "(also auto-read from work/uncertainties.json)")
    return parser


def main(argv: list[str] | None = None) -> int:
    # a non-UTF-8 console must not turn a working run into a crash
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):  # pragma: no cover - older/odd streams
            pass
    args = build_parser().parse_args(argv)
    if args.command == "prep":
        args.command = "extract"
    handlers = {
        "probe": cmd_probe,
        "extract": cmd_extract,
        "all": cmd_all,
        "finalize": cmd_finalize,
        "selfcheck": cmd_selfcheck,
    }
    try:
        return handlers[args.command](args)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - the skill must fail honestly, not silently
        import traceback

        traceback.print_exc()
        log(f"[error] {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
