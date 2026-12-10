# -*- coding: utf-8 -*-
"""tlcaser — read /input/case.json without assuming its schema.

The platform never published the case schema, so everything here is tolerant:
we look for the contract, the material, the scope and the target language under
several plausible names, record where each value came from, and degrade with an
explicit reason instead of guessing.

Nothing in this module imports a third-party package.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
DOC_EXT = {".pdf", ".txt", ".md", ".markdown", ".tex", ".xml", ".json", ".csv"}
SKIP_NAMES = {"task.md", "case.json", "readme.md", "submission.md", "skill.md"}
ARTIFACT_NAMES = {"bilingual.md", "needs_review.md", "glossary.md", "verification.md",
                  "example_bilingual.md", "example_result.json"}

CASE_ID_KEYS = ("case_id", "caseId", "id", "task_id", "case", "slug", "name")
TEXT_KEYS = ("task", "instruction", "instructions", "prompt", "question", "note",
             "description", "requirement", "requirements", "objective", "request")


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #

def sha256_file(path: str | Path, limit: int = 0) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
                if limit and fh.tell() > limit:
                    break
    except OSError:
        return ""
    return h.hexdigest()


def _is_prose(text: str) -> bool:
    if not isinstance(text, str) or len(text) < 120:
        return False
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    words = len(re.findall(r"[A-Za-z\u4e00-\u9fff]{2,}", text))
    return words >= 25 and text.count("\n") >= 1


def _looks_like_path(text: str) -> bool:
    if not isinstance(text, str) or len(text) > 400 or "\n" in text:
        return False
    low = text.strip().lower()
    if low.startswith(("http://", "https://")):
        return False
    return os.path.splitext(low)[1] in DOC_EXT | IMAGE_EXT and not low.endswith("case.json")


def _walk_strings(node: Any, path: str = "") -> Iterable[Tuple[str, str]]:
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _walk_strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk_strings(v, f"{path}[{i}]")


# --------------------------------------------------------------------------- #
# material discovery
# --------------------------------------------------------------------------- #

@dataclass
class Material:
    kind: str                  # "pdf" | "text" | "unsupported"
    label: str                 # human name, e.g. file name or "case.json#material"
    path: Optional[str] = None
    text: Optional[str] = None
    source_key: str = ""
    sha256: str = ""
    bytes: int = 0
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "label": self.label, "path": self.path,
                "source_key": self.source_key, "sha256": self.sha256,
                "bytes": self.bytes, "note": self.note,
                "inline_chars": len(self.text or "")}


def _resolve(path_text: str, case_dir: Path) -> Optional[str]:
    raw = path_text.strip().strip('"').strip("'")
    if not raw:
        return None
    candidates = [raw]
    if not os.path.isabs(raw):
        candidates += [
            os.path.join(str(case_dir), raw),
            os.path.join("/input", raw),
            os.path.join(os.getcwd(), raw),
            os.path.join("/app", raw),
        ]
    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def discover_materials(case: Dict[str, Any], case_path: Optional[str]) -> Tuple[List[Material], List[Dict[str, Any]]]:
    """Find the material(s) a case wants translated, plus a log of what was tried."""
    case_dir = Path(case_path).parent if case_path else Path("/input")
    tried: List[Dict[str, Any]] = []
    found: List[Material] = []
    seen: set = set()

    def add_path(path: str, label: str, key: str) -> None:
        ext = os.path.splitext(path)[1].lower()
        if ext in IMAGE_EXT:
            mat = Material(kind="unsupported", label=label, path=path, source_key=key,
                           sha256=sha256_file(path), bytes=_size(path),
                           note="image material: needs OCR/render tool, not handled by text pipeline")
        elif ext == ".pdf":
            mat = Material(kind="pdf", label=label, path=path, source_key=key,
                           sha256=sha256_file(path), bytes=_size(path))
        elif ext in (".txt", ".md", ".markdown", ".tex"):
            mat = Material(kind="text", label=label, path=path, source_key=key,
                           sha256=sha256_file(path), bytes=_size(path))
        else:
            mat = Material(kind="unsupported", label=label, path=path, source_key=key,
                           sha256=sha256_file(path), bytes=_size(path),
                           note="unsupported material format for the translation pipeline")
        if path not in seen:
            seen.add(path)
            found.append(mat)

    # 1) explicit path fields first (they are the strongest signal)
    priority = ("material", "materials", "file", "files", "pdf", "paper", "document",
                "documents", "source", "sources", "input", "inputs", "attachments")
    flat = list(_walk_strings(case))
    declared_any = False
    for key, value in flat:
        leaf = key.split(".")[-1].split("[")[0]
        if leaf not in priority and not _looks_like_path(value):
            continue
        resolved = _resolve(value, case_dir) if _looks_like_path(value) else None
        if resolved:
            add_path(resolved, os.path.basename(resolved), key)
            declared_any = True
        else:
            tried.append({"key": key, "value": value[:120], "result": "not a resolvable file path"})
            if leaf in priority and _looks_like_path(value):
                declared_any = True

    # 2) inline prose material (a case may paste the text instead of a path)
    if not found:
        for key, value in flat:
            leaf = key.split(".")[-1].split("[")[0]
            if leaf in ("material", "text", "content", "source", "input", "document") and _is_prose(value):
                found.append(Material(kind="text", label=f"{key} (inline)", text=value,
                                      source_key=key, sha256=hashlib.sha256(value.encode("utf-8")).hexdigest(),
                                      bytes=len(value.encode("utf-8")), note="inline text material"))

    # 3) scan the obvious material next to the case / in /input when the case names no
    #    material at all. Only direct children are considered, PDFs win over text, and
    #    skill artifacts are skipped: a fallback scan must not turn unrelated files into
    #    translation material, and a declared-but-missing path must be reported as such.
    if not found and not declared_any:
        for root in [case_dir, Path("/input")]:
            if not root.is_dir():
                continue
            pdfs, texts = [], []
            for path in sorted(root.iterdir()):
                if not path.is_file():
                    continue
                suffix = path.suffix.lower()
                if suffix == ".pdf":
                    pdfs.append(path)
                elif suffix in {".txt", ".md", ".markdown", ".tex"}:
                    if path.name.lower() in SKIP_NAMES or path.name.lower() in ARTIFACT_NAMES:
                        continue
                    texts.append(path)
            chosen = (pdfs or texts)[:3]
            for path in chosen:
                add_path(str(path), path.name, "scan")
                tried.append({"key": "scan", "value": str(path), "result": "used by directory scan"})
            if found:
                if len(pdfs) > 3 or len(texts) > 3:
                    tried.append({"key": "scan", "value": "", "result":
                                  "more than 3 candidate files; only the first three were used"})
                break

    if not found:
        tried.append({"key": "<all>", "value": "", "result": "no material found in case.json or /input"})
    return found, tried


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


# --------------------------------------------------------------------------- #
# case-level facts
# --------------------------------------------------------------------------- #

def load_case(path: Optional[str]) -> Tuple[Dict[str, Any], List[str]]:
    """Read case.json; fall back to an empty case rather than crashing."""
    warnings: List[str] = []
    if not path:
        return {}, ["no case path given"]
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}, [f"case file not found: {path}"]
    except json.JSONDecodeError as exc:
        return {}, [f"case file is not valid JSON ({exc}); continuing with an empty case"]
    except OSError as exc:
        return {}, [f"case file unreadable ({exc})"]
    if not isinstance(data, dict):
        return {}, ["case.json root is not an object; treating as empty"]
    return data, warnings


def case_id(case: Dict[str, Any], materials: List[Material]) -> Tuple[str, str]:
    """Return (case_id, where_it_came_from). Never invent a semantic id."""
    for key in CASE_ID_KEYS:
        value = case.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip(), key
    inner = case.get("case") if isinstance(case.get("case"), dict) else {}
    for key in CASE_ID_KEYS:
        value = inner.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip(), f"case.{key}"
    seeds = [m.sha256 or m.label for m in materials] or ["no-material"]
    digest = hashlib.sha256("|".join(seeds).encode("utf-8")).hexdigest()[:12]
    return f"derived-{digest}", "sha256-derived (case.json carried no case id)"


def case_text(case: Dict[str, Any]) -> str:
    """The free-text instruction of the case, if any."""
    parts: List[str] = []
    for key in TEXT_KEYS:
        value = case.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
        elif isinstance(value, dict):
            for k in ("text", "instruction", "prompt", "content"):
                if isinstance(value.get(k), str):
                    parts.append(value[k])
    task = case.get("task")
    if isinstance(task, dict):
        parts.extend(str(v) for v in task.values() if isinstance(v, str))
    return "\n".join(parts).strip()


# --------------------------------------------------------------------------- #
# scope (which pages / sections the case asks for)
# --------------------------------------------------------------------------- #

@dataclass
class Scope:
    pages: Optional[Tuple[int, int]] = None
    sections: List[str] = field(default_factory=list)
    raw: str = ""
    source: str = "default: every translatable block"

    def to_dict(self) -> Dict[str, Any]:
        return {"pages": list(self.pages) if self.pages else None,
                "sections": list(self.sections),
                "decided_from": self.source}


_SECTION_RE = re.compile(r"(?:第\s*(\d+(?:\.\d+)*)\s*(?:节|章)|section\s+(\d+(?:\.\d+)*)|§\s*(\d+(?:\.\d+)*))", re.I)
_PAGE_RE = re.compile(r"(?:第\s*(\d+)\s*[-–~至到]\s*(\d+)\s*页|pages?\s*(\d+)\s*[-–~to]+\s*(\d+)|第\s*(\d+)\s*页)", re.I)


def parse_scope(case: Dict[str, Any], task_text: str) -> Scope:
    scope = Scope()

    # explicit structured hints
    for key in ("pages", "page_range", "page_scope"):
        value = case.get(key)
        pages = _coerce_pages(value)
        if pages:
            scope.pages, scope.source = pages, f"case.json[{key}]"
    for key in ("sections", "section", "section_range", "scope"):
        value = case.get(key)
        secs = _coerce_sections(value)
        if secs and key != "scope":
            scope.sections, scope.source = secs, f"case.json[{key}]"
        elif secs:
            scope.sections = secs
            scope.source = f"case.json[{key}]"

    # free text hints only for what is still unknown
    evidence = " ".join([task_text or "", str(case.get("scope") or "")]).strip()
    if evidence:
        if scope.pages is None:
            pages = _pages_from_text(evidence)
            if pages:
                scope.pages, scope.source = pages, "task text (page range)"
        if not scope.sections:
            secs = _sections_from_text(evidence)
            if secs:
                scope.sections, scope.source = secs, "task text (section range)"
    return scope


def _coerce_pages(value: Any) -> Optional[Tuple[int, int]]:
    if isinstance(value, (int, float)) and value > 0:
        return (1, int(value))
    if isinstance(value, str):
        return _pages_from_text(value)
    if isinstance(value, dict):
        for k in ("first", "start", "from", "pages", "range"):
            if k in value:
                got = _coerce_pages(value[k])
                if got:
                    return got
        for k in ("last", "end", "to"):
            if k in value and isinstance(value[k], (int, float)):
                return (1, int(value[k]))
    if isinstance(value, list) and value:
        nums = [int(v) for v in value if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit())]
        if nums:
            return (min(nums), max(nums))
    return None


def _pages_from_text(text: str) -> Optional[Tuple[int, int]]:
    m = _PAGE_RE.search(text)
    if not m:
        return None
    groups = [g for g in m.groups() if g]
    try:
        if len(groups) >= 2:
            a, b = int(groups[0]), int(groups[1])
            return (min(a, b), max(a, b))
        if groups:
            p = int(groups[0])
            return (p, p)
    except (TypeError, ValueError):
        return None
    return None


def _coerce_sections(value: Any) -> List[str]:
    if isinstance(value, str):
        return _sections_from_text(value)
    if isinstance(value, list):
        out: List[str] = []
        for item in value:
            if isinstance(item, (str, int, float)):
                out.extend(_sections_from_text(str(item)))
        return _dedupe(out)
    if isinstance(value, dict):
        for key in ("sections", "include", "ids", "range"):
            if key in value:
                return _coerce_sections(value[key])
    return []


def _sections_from_text(text: str) -> List[str]:
    out: List[str] = []
    for m in _SECTION_RE.finditer(text):
        num = next((g for g in m.groups() if g), "")
        if num:
            out.append(num)
    # ranges written as 3.1–3.3 / 3.1 to 3.3 next to a section keyword
    for m in re.finditer(r"(\d+(?:\.\d+)*)\s*[-–~至到]\s*(\d+(?:\.\d+)*)", text):
        if _SECTION_RE.search(text[max(0, m.start() - 12):m.end() + 12]):
            out.extend(_section_span(m.group(1), m.group(2)))
    return _dedupe(out)


def _section_span(a: str, b: str) -> List[str]:
    try:
        pa = [int(x) for x in a.split(".")]
        pb = [int(x) for x in b.split(".")]
    except ValueError:
        return [a, b]
    if len(pa) != len(pb) or pa[0] != pb[0]:
        return [a, b]
    if len(pa) == 1:
        return [str(i) for i in range(pa[0], pb[0] + 1)]
    return [f"{pa[0]}.{i}" for i in range(pa[1], pb[1] + 1)]


def _dedupe(items: List[str]) -> List[str]:
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


# --------------------------------------------------------------------------- #
# languages
# --------------------------------------------------------------------------- #

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def cjk_ratio(text: str) -> float:
    text = text or ""
    letters = [ch for ch in text if not ch.isspace()]
    if not letters:
        return 0.0
    return len(_CJK_RE.findall(text)) / len(letters)


def infer_languages(case: Dict[str, Any], sample: str) -> Dict[str, str]:
    """Decide source/target language honestly; record why."""
    declared_target = ""
    for key, value in _walk_strings(case):
        leaf = key.split(".")[-1].split("[")[0].lower()
        if leaf in ("target_language", "target_lang", "targetlocale", "language", "lang",
                    "to", "direction", "translation_language", "target"):
            if isinstance(value, str) and 2 <= len(value) <= 30:
                declared_target = value
                break
    text = case_text(case).lower()
    pair = ""
    if any(k in text for k in ("中译英", "译成英文", "translate into english", "into english", "英译")):
        pair = "en"
    elif any(k in text for k in ("英译中", "译成中文", "translate into chinese", "into chinese", "中文译文", "简体中文")):
        pair = "zh"

    source = "zh" if cjk_ratio(sample) >= 0.15 else "en"
    target = ""
    reason = "inferred from material script"
    if pair:
        target, reason = pair, "declared in the case task text"
    elif declared_target:
        low = declared_target.lower()
        if any(k in low for k in ("chinese", "中文", "zh", "cmn")):
            target = "zh"
        elif any(k in low for k in ("english", "英文", "en-", " en", "en_")):
            target = "en"
        if target:
            reason = "declared in case.json fields"
    if not target:
        target = "zh" if source == "en" else "en"
        reason = "default from material script (no explicit target found)"
    if target == source:
        target = "zh" if source == "en" else "en"
        reason += "; target equalled source, flipped to keep the task a translation"
    names = {"zh": "Simplified Chinese (zh-CN)", "en": "English (en)"}
    return {"source_language": source, "target_language": target,
            "target_language_name": names.get(target, target),
            "decided_by": reason, "declared_target_value": declared_target or pair}


# --------------------------------------------------------------------------- #
# one-shot convenience
# --------------------------------------------------------------------------- #

@dataclass
class CaseFacts:
    case: Dict[str, Any] = field(default_factory=dict)
    path: Optional[str] = None
    case_id: str = ""
    case_id_source: str = ""
    materials: List[Material] = field(default_factory=list)
    material_log: List[Dict[str, Any]] = field(default_factory=list)
    scope: Scope = field(default_factory=Scope)
    languages: Dict[str, str] = field(default_factory=dict)
    task_text: str = ""
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_path": self.path,
            "case_id": self.case_id,
            "case_id_source": self.case_id_source,
            "materials": [m.to_dict() for m in self.materials],
            "material_log": self.material_log,
            "scope": self.scope.to_dict(),
            "languages": self.languages,
            "task_text_chars": len(self.task_text),
            "warnings": self.warnings,
            "case_keys": sorted(self.case.keys()),
        }


def read_facts(case_path: Optional[str], sample_text: str = "") -> CaseFacts:
    facts = CaseFacts(path=case_path)
    facts.case, facts.warnings = load_case(case_path)
    facts.materials, facts.material_log = discover_materials(facts.case, case_path)
    facts.case_id, facts.case_id_source = case_id(facts.case, facts.materials)
    facts.task_text = case_text(facts.case)
    facts.scope = parse_scope(facts.case, facts.task_text)
    facts.languages = infer_languages(facts.case, sample_text)
    if not facts.materials:
        facts.warnings.append("no material discovered: the case gave no resolvable path and /input had none")
    return facts
