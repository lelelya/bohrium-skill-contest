# -*- coding: utf-8 -*-
"""lexicon — the controlled vocabulary, loaded once from `lexicon.json`.

Everything the extractor can name is declared here: entity-bearing term lists, relation
verb patterns, stance markers and the section-name map. Editing `lexicon.json` changes
behaviour without touching code, which is what makes this reusable by another agent.

A damaged vocabulary file must not silently produce an empty graph: the load is tolerant
(BOM, trailing commas) and the failure reason is exposed so the run can degrade honestly.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_PATH = Path(__file__).with_name("lexicon.json")
LOAD_ERROR: str | None = None


def _load() -> dict:
    global LOAD_ERROR
    try:
        raw = _PATH.read_text(encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001
        LOAD_ERROR = f"lexicon.json unreadable: {exc}"
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        try:
            data = json.loads(re.sub(r",(\s*[\]}])", r"\1", raw))
            LOAD_ERROR = f"lexicon.json had a JSON defect ({exc.msg}); trailing commas were repaired at load time"
        except json.JSONDecodeError as exc2:
            LOAD_ERROR = f"lexicon.json unparsable: {exc2.msg}"
            return {}
    if not isinstance(data, dict) or not data.get("relation_patterns"):
        LOAD_ERROR = LOAD_ERROR or "lexicon.json has no relation patterns; relation recall will be zero"
        return data if isinstance(data, dict) else {}
    return data


LEXICON: dict = _load()


def _term_re(term: str) -> re.Pattern:
    body = r"\s+".join(re.escape(part) for part in term.split())
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


class Vocabulary:
    """Compiled views over LEXICON with longest-match typing."""

    def __init__(self, data: dict | None = None) -> None:
        data = LEXICON if data is None else data
        self.raw = data
        self.section_map: dict[str, list[str]] = data.get("section_map", {}) or {}
        self.method_terms = data.get("method_terms", []) or []
        self.task_terms = data.get("task_terms", []) or []
        self.metric_terms = data.get("metric_terms", []) or []
        self.dataset_terms = data.get("dataset_terms", []) or []
        self.material_terms = data.get("material_terms", []) or []
        self.method_markers = {m.lower() for m in data.get("method_markers", []) or []}
        self.task_markers = {m.lower() for m in data.get("task_markers", []) or []}
        self.metric_markers = {m.lower() for m in data.get("metric_markers", []) or []}
        self.dataset_markers = {m.lower() for m in data.get("dataset_markers", []) or []}
        self.material_markers = {m.lower() for m in data.get("material_markers", []) or []}
        self.stop_terms = {t.lower() for t in data.get("concept_stop_terms", []) or []}
        self.conditions = data.get("condition_prepositions", []) or []
        self.uncertainty_wording = [w.strip() for w in data.get("uncertainty_wording", []) or []]
        self.stance_markers = {k: [m.lower() for m in v] for k, v in (data.get("stance_markers") or {}).items()}
        self.relation_patterns = []
        for item in data.get("relation_patterns", []) or []:
            try:
                self.relation_patterns.append((item["type"], re.compile(item["pattern"], re.IGNORECASE)))
            except Exception:  # noqa: BLE001
                continue
        self._compiled: dict[str, list[tuple[str, re.Pattern]]] = {
            "method": [(t, _term_re(t)) for t in self.method_terms],
            "task": [(t, _term_re(t)) for t in self.task_terms],
            "metric": [(t, _term_re(t)) for t in self.metric_terms],
            "dataset": [(t, _term_re(t)) for t in self.dataset_terms],
            "material": [(t, _term_re(t)) for t in self.material_terms],
        }

    def term_hits(self, text: str) -> list[tuple[str, str, int, int]]:
        """(type, surface, start, end) for every lexicon term present, longest-first."""
        hits: list[tuple[str, str, int, int]] = []
        for etype in ("metric", "dataset", "material", "method", "task"):
            for term, pattern in self._compiled.get(etype, []):
                for m in pattern.finditer(text):
                    hits.append((etype, m.group(0), m.start(), m.end()))
        hits.sort(key=lambda h: (-(h[3] - h[2]), h[2]))
        chosen: list[tuple[str, str, int, int]] = []
        for hit in hits:
            if any(not (hit[3] <= c[2] or hit[2] >= c[3]) for c in chosen):
                continue
            if hit[1].lower() in self.stop_terms:
                continue
            chosen.append(hit)
        return sorted(chosen, key=lambda h: h[2])

    def type_for_head(self, head: str) -> str | None:
        """Classify a noun phrase by its head noun (used for acronym expansions)."""
        head = head.lower().strip(" .-")
        if not head:
            return None
        if head in self.metric_markers or head in {t.lower() for t in self.metric_terms}:
            return "metric"
        if head in self.dataset_markers:
            return "dataset"
        if head in self.material_markers:
            return "material"
        if head in self.task_markers:
            return "task"
        if head in self.method_markers:
            return "method"
        for etype, terms in (("metric", self.metric_terms), ("dataset", self.dataset_terms),
                             ("material", self.material_terms), ("method", self.method_terms),
                             ("task", self.task_terms)):
            if head in {t.lower() for t in terms}:
                return etype
        return None


_VOCAB: Vocabulary | None = None


def vocab() -> Vocabulary:
    global _VOCAB
    if _VOCAB is None:
        _VOCAB = Vocabulary()
    return _VOCAB


def section_map() -> dict[str, list[str]]:
    return vocab().section_map
