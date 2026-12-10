# -*- coding: utf-8 -*-
"""inputs — find the case, find the material, build the source set.

What the challenge promises at runtime (task.md "输入修订"): a case directory carrying
`case.json`, `task.md`, `corpus-manifest.json`, `material.json` (paragraph index of both
papers), `primary-material.json` (original paper), `secondary-material.json` (new paper) and
`secondary-publisher.xml` (for checking linearised formulas). What it may actually look like
is unknown, so discovery is name-first and shape-second, never assumption-first.

Hard rules encoded here:
  * the root DOI/title/authors of a case belong to the FIRST paper only;
  * a paragraph is identified by its organizer JATS id, never by a PDF page;
  * duplicate copies of the same paragraph (material.json vs primary-material.json) are
    collapsed by (source, text hash) and the collapse is counted, not hidden.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import reader
from .reader import Paragraph, sha

MATERIAL_EXT = {".json", ".xml", ".pdf", ".txt", ".md", ".jats"}
SKIP_NAMES = {"task.md", "skill.md", "readme.md", "submission.md", "github_url.txt"}
CASE_CANDIDATES = (
    "/input/case.json", "/app/input/case.json", "./case.json", "./input/case.json",
)
INPUT_DIR_CANDIDATES = ("/input", "/app/input", "./input", "./")
METADATA_KEYS = ("doi", "title", "authors", "author", "year", "journal", "license", "license_url",
                 "sha256", "hash", "pmcid", "pmid", "url", "name")


@dataclass
class Source:
    source_id: str
    label: str = ""
    role: str = "extra"                     # primary | secondary | extra
    paragraphs: list[Paragraph] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    metadata_basis: str = "unknown"
    backend: str = "json"
    files: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def meta(self, key: str, default: Any = None) -> Any:
        value = self.metadata.get(key)
        return value if value not in (None, "", []) else default


@dataclass
class CaseInput:
    case: dict
    case_path: str
    case_id: str
    input_dir: str
    contract: Any
    questions: list[str]
    sources: list[Source]
    manifest: list[dict]
    files_seen: list[dict]
    notes: list[dict]
    task_md: str = ""

    def as_public(self) -> dict:
        return {
            "case_path": self.case_path,
            "input_dir": self.input_dir,
            "files_seen": self.files_seen,
            "manifest_entries": len(self.manifest),
            "sources": [
                {"source_id": s.source_id, "label": s.label, "role": s.role,
                 "backend": s.backend, "paragraphs": len(s.paragraphs),
                 "files": s.files, "metadata_basis": s.metadata_basis,
                 "issues": s.issues}
                for s in self.sources
            ],
            "notes": self.notes,
        }


# --------------------------------------------------------------------------- #
# pdf backends — tiered probe, most capable first, stdlib-only fallback last
# --------------------------------------------------------------------------- #

def _pdf_blocks_pdftotext(path: str) -> list[str] | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-enc", "UTF-8", path, "-"], capture_output=True, timeout=120)
        if out.returncode != 0:
            return None
        text = out.stdout.decode("utf-8", "replace")
        return [b.strip() for b in re.split(r"\n\s*\n|\f", text) if b.strip()]
    except Exception:  # noqa: BLE001
        return None


def _pdf_blocks_pymupdf(path: str) -> list[str] | None:
    try:
        import fitz  # type: ignore  # guarded, optional
    except Exception:  # noqa: BLE001
        return None
    try:
        blocks: list[str] = []
        with fitz.open(path) as doc:
            for page in doc:
                for block in page.get_text("blocks"):
                    text = (block[4] or "").strip()
                    if text:
                        blocks.append(text)
        return blocks
    except Exception:  # noqa: BLE001
        return None


def _pdf_blocks_pdfplumber(path: str) -> list[str] | None:
    try:
        import pdfplumber  # type: ignore  # guarded, optional
    except Exception:  # noqa: BLE001
        return None
    try:
        blocks = []
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                blocks.extend([b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()])
        return blocks
    except Exception:  # noqa: BLE001
        return None


def _pdf_blocks_pypdf(path: str) -> list[str] | None:
    try:
        from pypdf import PdfReader  # type: ignore  # guarded, optional
    except Exception:  # noqa: BLE001
        return None
    try:
        blocks = []
        for page in PdfReader(path).pages:
            text = page.extract_text() or ""
            blocks.extend([b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()])
        return blocks
    except Exception:  # noqa: BLE001
        return None


def _pdf_blocks_minipdf(path: str) -> list[str] | None:
    try:
        from .pdfmini import PDFError, parse_document  # vendored, stdlib only
    except Exception:  # noqa: BLE001
        return None
    try:
        doc = parse_document(path)
    except Exception:  # noqa: BLE001
        return None
    blocks: list[str] = []
    for page in getattr(doc, "pages", []):
        lines: dict[int, list[tuple[float, str]]] = {}
        for run in getattr(page, "runs", []):
            text = getattr(run, "text", "") or ""
            if not text.strip():
                continue
            y = int(round(getattr(run, "y", 0.0) / 3.0))
            lines.setdefault(y, []).append((getattr(run, "x", 0.0), text))
        buf: list[str] = []
        for y in sorted(lines):
            line = "".join(t for _, t in sorted(lines[y], key=lambda p: p[0])).strip()
            if line:
                buf.append(line)
        joined = "\n".join(buf)
        blocks.extend([b.strip() for b in re.split(r"\n\s*\n", joined) if len(b.strip()) > 30])
    return blocks


PDF_BACKENDS = (
    ("pdftotext", _pdf_blocks_pdftotext),
    ("pymupdf", _pdf_blocks_pymupdf),
    ("pdfplumber", _pdf_blocks_pdfplumber),
    ("pypdf", _pdf_blocks_pypdf),
    ("minipdf", _pdf_blocks_minipdf),
)


def read_pdf(path: str, notes: list[dict]) -> tuple[list[Paragraph], str]:
    attempted = []
    for name, fn in PDF_BACKENDS:
        blocks = fn(path)
        attempted.append({"backend": name, "blocks": len(blocks) if blocks else 0})
        if blocks and sum(len(b) for b in blocks) > 400:
            paras = []
            for i, block in enumerate(blocks):
                if len(block) < 40:
                    continue
                paras.append(Paragraph(source_id="", paragraph_id=f"b{i + 1:04d}", text=block,
                                       section="body", locator_kind="text_block",
                                       order=len(paras)))
            if paras:
                notes.append({"kind": "pdf_backend", "file": os.path.basename(path),
                              "backend": name, "attempted": attempted,
                              "note": "paragraph ids are text-block indices of the supplied file, not PDF pages"})
                return paras, name
    notes.append({"kind": "pdf_unreadable", "file": os.path.basename(path), "attempted": attempted,
                  "note": "no backend produced a text layer (scanned or encrypted); no content invented"})
    return [], "none"


# --------------------------------------------------------------------------- #
# discovery
# --------------------------------------------------------------------------- #

def _candidate_case_paths(case_arg: str | None, input_arg: str | None) -> list[str]:
    out: list[str] = []
    if case_arg:
        out.append(case_arg)
    env = os.environ.get("PA10_CASE")
    if env:
        out.append(env)
    if input_arg:
        out.append(str(Path(input_arg) / "case.json"))
    out.extend(CASE_CANDIDATES)
    return out


def _find_dir_with_case(start: Path) -> Path | None:
    for cand in (start, start / "input", start.parent / "input"):
        if (cand / "case.json").is_file():
            return cand
    return None


def locate_case(case_arg: str | None, input_arg: str | None) -> tuple[dict, str, str]:
    for raw in _candidate_case_paths(case_arg, input_arg):
        path = Path(raw)
        if path.is_file():
            return _load_json(path), str(path), str(path.parent)
    for base in [Path.cwd(), Path("/input"), Path("/app/input"), Path("/app")]:
        if not base.exists():
            continue
        found = _find_dir_with_case(base)
        if found:
            return _load_json(found / "case.json"), str(found / "case.json"), str(found)
    return {}, "", os.getcwd()


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {"_root": data}
    except Exception:  # noqa: BLE001
        try:  # tolerate a BOM or latin-1 leftovers once
            data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
            return data if isinstance(data, dict) else {"_root": data}
        except Exception:  # noqa: BLE001
            return {}


def _scan(input_dir: Path) -> list[Path]:
    files: list[Path] = []
    skip_dirs = {"output", "outputs", "out", "work", "results", "logs", "__pycache__"}
    for base in [input_dir, input_dir / "materials", input_dir / "input", input_dir / "data"]:
        if not base.is_dir():
            continue
        for entry in sorted(base.rglob("*")):
            if entry.is_file() and entry.suffix.lower() in MATERIAL_EXT:
                if entry.name.lower() in SKIP_NAMES or entry.name == "case.json":
                    continue
                if input_dir not in entry.parents and entry.parent != input_dir:
                    continue
                if skip_dirs & {part.lower() for part in entry.relative_to(input_dir).parts[:-1]}:
                    continue
                if entry not in files:
                    files.append(entry)
        if files:
            break
    return files


def _role_hint(name: str) -> str:
    low = name.lower()
    if "manifest" in low:
        return "manifest"
    if "publisher" in low or "secondary-publisher" in low:
        return "publisher_xml"
    if low.startswith("primary") or "_primary" in low or "original" in low:
        return "primary"
    if low.startswith("secondary") or "_secondary" in low or "new-material" in low:
        return "secondary"
    if low.startswith("material"):
        return "index"
    return "extra"


def _questions_from_case(case: dict) -> list[str]:
    out: list[str] = []
    for key in ("questions", "queries", "query_questions", "query", "asks", "prompts", "tasks", "instructions"):
        value = case.get(key)
        for item in _flatten_questions(value):
            if item and item not in out:
                out.append(item)
    contract = case.get("output_contract") or case.get("outputContract")
    for item in _flatten_questions(contract.get("questions") if isinstance(contract, dict) else None):
        if item not in out:
            out.append(item)
    return [q for q in out if len(q) > 8][:12]


def _flatten_questions(value: Any, depth: int = 0) -> list[str]:
    if depth > 3 or value is None:
        return []
    if isinstance(value, str):
        return [value.strip()]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            out.extend(_flatten_questions(item, depth + 1))
        return out
    if isinstance(value, dict):
        for key in ("question", "q", "text", "prompt", "ask", "description"):
            if isinstance(value.get(key), str):
                return [value[key].strip()]
        out = []
        for item in value.values():
            out.extend(_flatten_questions(item, depth + 1))
        return out
    return []


def _manifest_entries(records: list[dict]) -> list[dict]:
    entries: list[dict] = []
    for record in records:
        low = {str(k).lower(): v for k, v in record.items()}
        if not any(k in low for k in METADATA_KEYS):
            continue
        entry = {
            "doi": _as_text(low.get("doi")),
            "title": _as_text(low.get("title")),
            "authors": _as_authors(low.get("authors") or low.get("author")),
            "year": _as_text(low.get("year") or low.get("publication_year")),
            "journal": _as_text(low.get("journal") or low.get("venue")),
            "license": _as_text(low.get("license")),
            "license_url": _as_text(low.get("license_url")),
            "sha256": _as_text(low.get("sha256") or low.get("hash")),
            "pmcid": _as_text(low.get("pmcid")),
            "pmid": _as_text(low.get("pmid")),
            "url": _as_text(low.get("url")),
        }
        if any(v for k, v in entry.items() if k != "authors"):
            entries.append({k: v for k, v in entry.items() if v not in (None, "", [])})
    return entries


def _as_text(value: Any) -> str | None:
    if isinstance(value, (str, int, float)):
        text = str(value).strip()
        return text or None
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
        return "; ".join(v.strip() for v in value if v.strip()) or None
    return None


def _as_authors(value: Any) -> list[str]:
    if isinstance(value, str):
        return [a.strip() for a in re.split(r"[;,]", value) if a.strip()]
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                name = item.get("name") or " ".join(
                    str(item.get(k) or "") for k in ("given", "family", "surname", "given-names"))
                name = re.sub(r"\s+", " ", str(name)).strip()
                if name:
                    out.append(name)
        return out
    return []


def _match_manifest(entries: list[dict], source: Source) -> dict:
    doi = (source.meta("doi") or "").lower()
    pmcid = (source.source_id or "").upper()
    for entry in entries:
        if doi and entry.get("doi") and entry["doi"].lower() == doi:
            return entry
        if pmcid.startswith("PMC") and entry.get("pmcid") and entry["pmcid"].upper() == pmcid:
            return entry
    for entry in entries:
        title = (entry.get("title") or "").lower().strip(" .")
        own = (source.meta("title") or "").lower().strip(" .")
        if title and own and (title[:60] == own[:60]):
            return entry
    return {}


# --------------------------------------------------------------------------- #
# assembly
# --------------------------------------------------------------------------- #

def load_inputs(case_arg: str | None, input_arg: str | None) -> CaseInput:
    case, case_path, input_dir = locate_case(case_arg, input_arg)
    notes: list[dict] = []
    files_seen: list[dict] = []
    contract = case.get("output_contract") or case.get("outputContract")
    case_id = str(case.get("case_id") or case.get("id") or case.get("caseId") or "").strip()

    base = Path(input_dir)
    files = _scan(base)
    if not files:
        notes.append({"kind": "no_material_files", "input_dir": str(base),
                      "note": "no .json/.xml/.pdf/.txt material found next to the case file"})

    section_map = {}
    try:
        from .lexicon import LEXICON  # lazy: keeps this module import-light
        section_map = LEXICON.get("section_map", {})
    except Exception:  # noqa: BLE001
        section_map = {}

    sources: dict[str, Source] = {}
    manifest: list[dict] = []
    publisher_xml: list[tuple[str, list[Paragraph], dict]] = []
    dedupe_hits = 0
    ordered_roles: list[str] = []

    # primary/secondary first so that an aggregate index cannot win the source race
    files.sort(key=lambda p: ({"primary": 0, "secondary": 1, "extra": 2, "index": 3}.get(_role_hint(p.name), 4), p.name))

    for path in files:
        role = _role_hint(path.name)
        size = path.stat().st_size
        record = {"file": path.name, "bytes": size, "role": role, "sha16": ""}
        try:
            record["sha16"] = sha(path.read_bytes().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            pass
        files_seen.append(record)
        suffix = path.suffix.lower()
        if role == "manifest":
            if suffix == ".json":
                data = _load_json(path)
                records = _collect_dicts(data)
                entries = _manifest_entries(records)
                manifest.extend(entries)
                record["manifest_entries"] = len(entries)
            continue

        paras: list[Paragraph] = []
        meta: dict = {}
        backend = "json"
        if suffix == ".pdf":
            paras, backend = read_pdf(str(path), notes)
        elif suffix == ".xml":
            try:
                xml_text = path.read_text(encoding="utf-8", errors="replace")
                paras, meta = reader.xml_paragraphs(xml_text, "", section_map)
                backend = "xml"
            except Exception as exc:  # noqa: BLE001
                notes.append({"kind": "xml_unreadable", "file": path.name, "error": str(exc)[:200]})
        elif suffix == ".json":
            data = _load_json(path)
            if not data:
                notes.append({"kind": "json_unreadable", "file": path.name,
                              "note": "not valid JSON; nothing invented from it"})
                continue
            paras, meta = reader.json_paragraphs(data, "", section_map)
            paper_meta = _paper_metadata_in(data)
            if paper_meta:
                meta.update(paper_meta)
            extra = _collect_dicts(data)
            entries = _manifest_entries(extra)
            if entries and not paras:
                manifest.extend(entries)
                record["manifest_entries"] = len(entries)
                continue
        else:
            try:
                paras, meta = reader.text_paragraphs(path.read_text(encoding="utf-8", errors="replace"), "", section_map)
                backend = "text"
            except Exception as exc:  # noqa: BLE001
                notes.append({"kind": "text_unreadable", "file": path.name, "error": str(exc)[:200]})
        record["paragraphs"] = len(paras)
        record["backend"] = backend
        if role == "publisher_xml":
            publisher_xml.append((path.name, paras, meta))
            continue
        if not paras:
            notes.append({"kind": "empty_material", "file": path.name,
                          "note": "parsed but produced no paragraph with usable text"})
            continue

        # assign this file's paragraphs to a source bucket
        buckets: dict[str, list[Paragraph]] = {}
        for para in paras:
            key = (para.source_id or "").strip()
            if not key or key.lower() in {"primary", "secondary", "paper1", "paper2", "paper_1", "paper_2", "new", "original"}:
                key = role if role in {"primary", "secondary"} else (key or "extra")
            buckets.setdefault(key, []).append(para)

        if role in {"primary", "secondary"}:
            merged = [p for ps in buckets.values() for p in ps]
            backends = [p.source_id for p in merged if p.source_id]
            sid = backends[0] if backends else role
            buckets = {sid: merged}

        if role not in ordered_roles:
            ordered_roles.append(role)

        for key, group in buckets.items():
            sid = _sanitize_source_id(key, role)
            src = sources.get(sid)
            if src is None:
                src = Source(source_id=sid, label=role if role in {"primary", "secondary"} else sid,
                             role=role if role in {"primary", "secondary"} else "extra",
                             metadata=dict({k: v for k, v in meta.items() if k != "abstract"}),
                             metadata_basis="jats_article_meta" if meta.get("format") == "jats" else "file",
                             backend=backend)
                sources[sid] = src
            elif backend != src.backend:
                src.backend = f"{src.backend}+{backend}"
            if path.name not in src.files:
                src.files.append(path.name)
            for para in group:
                key2 = (sid, sha(para.norm))
                if any((p.source_id, sha(p.norm)) == key2 for p in src.paragraphs):
                    continue
                para.source_id = sid
                para.order = len(src.paragraphs)
                src.paragraphs.append(para)

    if publisher_xml and len(sources) < 2:
        name, paras, meta = publisher_xml[0]
        same_paper = _same_paper(paras, meta, sources)
        if same_paper:
            notes.append({"kind": "publisher_xml_reference_only", "file": name,
                          "note": f"the publisher XML is another format of {same_paper} "
                                  f"(same DOI or mostly identical paragraphs); it is a cross-check copy, "
                                  f"not a second paper, and is not counted as cross-paper evidence"})
        else:
            notes.append({"kind": "publisher_xml_used_as_material", "file": name,
                          "note": "fewer than two material sources were found, so the publisher XML "
                                  "is the second source (its DOI/text differs from the first paper)"})
            src = Source(source_id="publisher", label="secondary", role="secondary",
                         metadata={k: v for k, v in meta.items() if k != "abstract"},
                         metadata_basis="jats_article_meta", backend="xml", files=[name])
            for i, para in enumerate(paras):
                para.source_id = "publisher"
                para.order = i
                src.paragraphs.append(para)
            if src.paragraphs:
                sources["publisher"] = src
    elif publisher_xml:
        notes.append({"kind": "publisher_xml_reference_only",
                      "files": [p[0] for p in publisher_xml],
                      "note": "kept out of the graph: it is a cross-check copy of already-supplied text, "
                              "and re-counting it would inflate cross-paper evidence"})

    # ---- stable ordering: primary, secondary, then the rest by id ----
    ordered = sorted(sources.values(), key=lambda s: ({"primary": 0, "secondary": 1}.get(s.role, 2), s.source_id))
    if not ordered:
        # last resort: the case file itself may carry the paragraphs inline
        inline, inline_meta = reader.json_paragraphs(case, "case-inline", section_map)
        if inline:
            src = Source(source_id="case-inline", label="primary", role="primary",
                         metadata=dict(_root_metadata(case)), metadata_basis="case.json",
                         backend="json-inline", files=[os.path.basename(case_path)])
            for i, para in enumerate(inline):
                para.source_id = "case-inline"
                para.order = i
                src.paragraphs.append(para)
            src.issues.append("paragraphs were embedded in case.json rather than supplied as a material file")
            ordered = [src]
            notes.append({"kind": "inline_material", "note": "paragraphs were read from case.json itself"})

    # ---- stable ordering: primary, secondary, then the rest by id ----
    ordered = sorted(ordered, key=lambda s: ({"primary": 0, "secondary": 1}.get(s.role, 2), s.source_id))
    if ordered and not any(s.role == "primary" for s in ordered):
        ordered[0].role = "primary"
        ordered[0].label = "primary"
    if len(ordered) > 1 and not any(s.role == "secondary" for s in ordered):
        ordered[1].role = "secondary"
        ordered[1].label = "secondary"

    # ---- metadata: manifest wins per paper, root metadata belongs to paper #1 ----
    for src in ordered:
        src.metadata["source_id"] = src.source_id
        src.metadata["role"] = src.role
        matched = _match_manifest(manifest, src) if manifest else {}
        if matched:
            src.metadata.update({k: v for k, v in matched.items() if v})
            src.metadata_basis = "corpus_manifest"
        src.metadata.setdefault("authors", src.metadata.get("authors") or [])
        if not src.meta("authors"):
            src.issues.append("authors not reported in material or manifest")

    root_meta = _root_metadata(case)
    if root_meta:
        primary = next((s for s in ordered if s.role == "primary"), None)
        if primary is not None:
            applied = []
            for key, value in root_meta.items():
                if primary.metadata.get(key) in (None, "", []):
                    primary.metadata[key] = value
                    applied.append(key)
            if applied:
                notes.append({"kind": "root_metadata_attributed",
                              "fields": applied, "source_id": primary.source_id,
                              "note": "root DOI/title/authors belong to the first paper only; "
                                      "never copied to the secondary paper"})
        else:
            notes.append({"kind": "root_metadata_unused", "note": "no source to attribute root metadata to"})

    for src in ordered:
        if not src.paragraphs:
            src.issues.append("no readable paragraph")
        if src.meta("doi") is None:
            src.issues.append("doi not reported")

    total_paras = sum(len(s.paragraphs) for s in ordered)
    if total_paras == 0:
        notes.append({"kind": "no_text", "note": "no source yielded a readable paragraph"})

    return CaseInput(
        case=case, case_path=case_path, case_id=case_id, input_dir=input_dir,
        contract=contract, questions=_questions_from_case(case), sources=ordered,
        manifest=manifest, files_seen=files_seen, notes=notes,
        task_md=_read_task_md(base),
    )


def _sanitize_source_id(value: str, role: str) -> str:
    text = re.sub(r"\s+", "-", str(value or "").strip())
    text = re.sub(r"[^\w./:-]", "", text)[:80]
    if not text or text.lower() in {"extra", "unknown"}:
        return role if role in {"primary", "secondary"} else "extra"
    return text


def _same_paper(paras: list[Paragraph], meta: dict, sources: dict[str, Source]) -> str:
    """Detect a second *format* of an already-supplied paper (same DOI or mostly same paragraphs).

    Counting it as a second paper would fabricate cross-paper evidence out of one paper that
    happens to arrive twice — the task forbids exactly that.
    """
    doi = str(meta.get("doi") or "").strip().lower()
    if doi:
        for src in sources.values():
            if str(src.meta("doi") or "").strip().lower() == doi:
                return src.source_id
    hashes = {sha(p.norm) for p in paras if len(p.norm) > 80}
    if not hashes:
        return ""
    for src in sources.values():
        theirs = {sha(p.norm) for p in src.paragraphs if len(p.norm) > 80}
        if not theirs:
            continue
        shared = len(hashes & theirs) / max(1, min(len(hashes), len(theirs)))
        if shared >= 0.5:
            return src.source_id
    return ""


def _root_metadata(case: dict) -> dict:
    out: dict = {}
    for key in ("doi", "title", "authors", "author", "year"):
        value = case.get(key)
        if value in (None, "", []):
            continue
        if key in {"authors", "author"}:
            authors = _as_authors(value)
            if authors:
                out["authors"] = authors
        else:
            text = _as_text(value)
            if text:
                out[key] = text
    return out


def _paper_metadata_in(data: Any) -> dict:
    """Metadata that a material file carries about its own paper (`paper`, `metadata`, …)."""
    if not isinstance(data, dict):
        return {}
    for key in ("paper", "metadata", "paper_metadata", "document", "article", "source", "publication"):
        candidate = data.get(key)
        if not isinstance(candidate, dict):
            continue
        out: dict = {}
        for field, aliases in (("doi", ("doi", "DOI", "identifier")),
                               ("title", ("title", "article_title")),
                               ("year", ("year", "publication_year", "pub_year")),
                               ("journal", ("journal", "venue", "journal_title")),
                               ("license", ("license", "licence")),
                               ("license_url", ("license_url", "licenseUrl", "licence_url"))):
            for alias in aliases:
                value = _as_text(candidate.get(alias))
                if value:
                    out[field] = value
                    break
        authors = _as_authors(candidate.get("authors") or candidate.get("author"))
        if authors:
            out["authors"] = authors
        if out:
            return out
    return {}


def _collect_dicts(node: Any, depth: int = 0) -> list[dict]:
    if depth > 10:
        return []
    out: list[dict] = []
    if isinstance(node, dict):
        out.append(node)
        for value in node.values():
            out.extend(_collect_dicts(value, depth + 1))
    elif isinstance(node, list):
        for item in node:
            out.extend(_collect_dicts(item, depth + 1))
    return out


def _read_task_md(base: Path) -> str:
    for name in ("task.md", "TASK.md"):
        path = base / name
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8", errors="replace")[:20000]
            except Exception:  # noqa: BLE001
                return ""
    return ""
