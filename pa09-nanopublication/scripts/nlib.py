# -*- coding: utf-8 -*-
"""nlib — material discovery, extraction, segmentation, source metadata.

Part of the pa09 Nanopublication skill. Standard library only on the import path:
every third-party PDF backend is imported lazily and probed, so the module still
works (with honest degradation) when the evaluation image has none of them.

Design rules
  - Never invent text: every quote later produced by ngrammar is a slice of
    `Block.text`, which is a slice of the extracted page text.
  - Record how the text was obtained (`backend`), because a reviewer must be able
    to reproduce the same blocks.
  - Text is normalised once, here: PDF line-joining, de-hyphenation and
    whitespace collapse.  The normalisation is named in the run record.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

NORMALISATION = "line_join+dehyphenate+unligate+span_repair+whitespace_collapse"

TEXT_SUFFIXES = {".txt", ".md", ".text", ".log"}
XML_SUFFIXES = {".xml", ".jats", ".nxml", ".html", ".htm"}
JSON_SUFFIXES = {".json", ".jsonl"}
PDF_SUFFIXES = {".pdf"}

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

# keys inside case.json that plausibly point at material
PATH_KEYS = {
    "material", "materials", "input", "inputs", "files", "file", "source_files",
    "document", "document_path", "doc_path", "paper", "paper_path", "pdf",
    "pdf_path", "path", "paths", "text_path", "article", "article_path",
    "primary_material", "secondary_material", "material_file", "sources",
}
INLINE_TEXT_KEYS = {
    "text", "content", "paragraphs", "abstract", "passage", "excerpt",
    "material_text", "full_text", "body", "chunk", "paragraph", "snippet",
}

MAX_MATERIAL_BYTES = 80 * 1024 * 1024


# --------------------------------------------------------------------------- #
# small utilities
# --------------------------------------------------------------------------- #
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


DEHYPHEN_RE = re.compile(r"(?<=\w)-\s*\n\s*(?=\w)")
WS_RE = re.compile(r"[ \t\u00a0\u2000-\u200b\u202f]+")
BLANKLINES_RE = re.compile(r"\n\s*\n+")
PLACEHOLDER_RE = re.compile(r"^\s*<(?P<tag>eos|image|figure|table|svg|br|/?\w+)\s*/?>\s*$", re.I)
# PDF extraction often splits a decimal or a hyphenated term across spans:
#   "28 . 4" -> "28.4",  "self - attention" -> "self-attention",  "28 %" -> "28%"
DECIMAL_SPLIT_RE = re.compile(r"(?<=\d)\s*\.\s*(?=\d)")
DASH_SPLIT_RE = re.compile(r"(?<=[A-Za-z0-9)\]])\s*-\s*(?=[A-Za-z0-9(\[])")
PERCENT_SPLIT_RE = re.compile(r"(?<=\d)\s+(?=\s*%)")
PAREN_SPACE_RE = re.compile(r"\(\s+|\s+\)")


DEHYPHEN_STOPWORDS = {
    "to", "and", "the", "of", "in", "on", "as", "is", "are", "was", "were", "a", "an", "at", "by",
    "for", "or", "with", "from", "that", "this", "than", "we", "it", "be", "not", "can", "which",
}
HYPHEN_BREAK_RE = re.compile(r"(?<=\w)-[ \t]*\n\s*(\w+)")


def _dehyphenate(text: str) -> tuple[str, int]:
    """Join words broken at a line end, but keep real compounds such as English-to."""
    count = 0

    def repl(match: re.Match) -> str:
        nonlocal count
        tail = match.group(1)
        if tail.lower() in DEHYPHEN_STOPWORDS or tail[:1].isupper():
            return "-" + tail
        count += 1
        return tail

    return HYPHEN_BREAK_RE.sub(repl, text), count


LIGATURE_MAP = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
    "\ufb05": "st", "\ufb06": "st", "\ufb0e": "ff", "\u00a0": " ",
}


def _unligate(text: str) -> tuple[str, int]:
    """Font encodings often deliver ligatures (ﬁ, ﬂ); restore the letters so quotes stay searchable."""
    count = 0
    for ligature, replacement in LIGATURE_MAP.items():
        if ligature in text:
            count += text.count(ligature)
            text = text.replace(ligature, replacement)
    return text, count


def normalise_block_text(raw: str) -> tuple[str, dict]:
    """Join wrapped PDF lines, undo end-of-line hyphenation, collapse whitespace.

    Also repairs the span-splitting artefacts above.  Every rule restores what the
    page visually shows and is named in `NORMALISATION`, so a reviewer knows why a
    quote may differ from a raw copy.
    """
    info = {"dehyphenated": 0, "lines_joined": 0, "span_repairs": 0, "ligatures": 0}
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    text, ligatures = _unligate(text)
    info["ligatures"] = ligatures
    text, n = _dehyphenate(text)
    info["dehyphenated"] = n
    lines = [WS_RE.sub(" ", ln).strip() for ln in text.split("\n")]
    kept = [ln for ln in lines if ln]
    info["lines_joined"] = max(0, len(kept) - 1)
    text = " ".join(kept)
    text = WS_RE.sub(" ", text).strip()
    text, n1 = DECIMAL_SPLIT_RE.subn(".", text)
    text, n2 = DASH_SPLIT_RE.subn("-", text)
    text, n3 = PERCENT_SPLIT_RE.subn("", text)
    text, n4 = PAREN_SPACE_RE.subn(lambda m: "(" if m.group(0).startswith("(") else ")", text)
    info["span_repairs"] = n1 + n2 + n3 + n4
    return text, info


# --------------------------------------------------------------------------- #
# material discovery
# --------------------------------------------------------------------------- #
def _walk_strings(value, out: list[str]) -> None:
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _walk_strings(v, out)
    elif isinstance(value, list):
        for v in value:
            _walk_strings(v, out)


def _looks_like_path(s: str) -> bool:
    if not s or len(s) > 400 or "\n" in s:
        return False
    suffix = os.path.splitext(s.lower())[1]
    if suffix in PDF_SUFFIXES | TEXT_SUFFIXES | XML_SUFFIXES | JSON_SUFFIXES:
        return True
    return ("/" in s or "\\" in s) and "." in os.path.basename(s)


def _resolve(candidate: str, bases: list[str]) -> str | None:
    if not candidate:
        return None
    if os.path.isabs(candidate):
        return candidate if os.path.isfile(candidate) else None
    for base in bases:
        p = os.path.join(base, candidate)
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def discover_material(case_path: str, case: dict) -> tuple[list[dict], dict]:
    """Return (materials, discovery_record). Materials are ordered, de-duplicated."""
    case_dir = os.path.dirname(os.path.abspath(case_path)) or "."
    bases = [case_dir, "/input", os.path.join(case_dir, "input")]
    found: list[dict] = []
    seen: set[str] = set()
    record = {"explicit": [], "scanned": [], "inline_text_blocks": 0, "warnings": []}

    def add(path: str, origin: str) -> None:
        real = os.path.abspath(path)
        if real in seen:
            return
        if os.path.getsize(real) > MAX_MATERIAL_BYTES:
            record["warnings"].append(f"material skipped (>{MAX_MATERIAL_BYTES} bytes): {os.path.basename(real)}")
            return
        seen.add(real)
        found.append({"path": real, "origin": origin})

    # 1. explicit pointers in case.json
    for key, value in case.items() if isinstance(case, dict) else []:
        if key in ("output_contract", "outputContract", "task", "instructions", "prompt"):
            continue
        strings: list[str] = []
        _walk_strings(value, strings)
        for s in strings:
            if not _looks_like_path(s):
                continue
            resolved = _resolve(s.strip(), bases)
            if resolved:
                add(resolved, f"case.json:{key}")
                record["explicit"].append({"key": key, "value": s, "resolved": os.path.basename(resolved)})

    # 2. inline text in case.json (explicit material for excerpt-style cases)
    inline = []
    if isinstance(case, dict):
        for key, value in case.items():
            if key in INLINE_TEXT_KEYS:
                if isinstance(value, str) and len(value.strip()) >= 40:
                    inline.append((key, value))
                elif isinstance(value, list):
                    joined = "\n\n".join(v for v in value if isinstance(v, str))
                    if len(joined.strip()) >= 40:
                        inline.append((key, joined))
    record["inline_text_blocks"] = len(inline)
    if inline and not found:
        joined = "\n\n".join(text for _key, text in inline)
        found.append(
            {
                "path": None,
                "origin": "case.json:inline:" + ",".join(k for k, _ in inline),
                "inline_text": joined,
                "kind_hint": "text",
            }
        )

    # 3. only when the case names nothing: scan the directory holding case.json
    case_abs = os.path.abspath(case_path)
    if not found:
        for base in [case_dir, "/input"]:
            if not base or not os.path.isdir(base):
                continue
            try:
                names = sorted(os.listdir(base))
            except OSError as exc:  # pragma: no cover - permission problems
                record["warnings"].append(f"cannot list {base}: {exc}")
                continue
            for name in names:
                full = os.path.join(base, name)
                if not os.path.isfile(full) or os.path.abspath(full) == case_abs:
                    continue
                suffix = os.path.splitext(name.lower())[1]
                if suffix in IMAGE_SUFFIXES:
                    continue
                if name.lower() in ("task.md", "case.json", "readme.md"):
                    continue
                if name.lower().endswith((".jsonl",)) or "decision" in name.lower():
                    continue
                if suffix in PDF_SUFFIXES | TEXT_SUFFIXES | XML_SUFFIXES | JSON_SUFFIXES:
                    add(full, f"scan:{os.path.basename(base)}")
                    record["scanned"].append(os.path.basename(full))
    return found, record


def material_meta(mat: dict) -> dict:
    path = mat.get("path")
    if path:
        suffix = os.path.splitext(path.lower())[1]
        kind = (
            "pdf" if suffix in PDF_SUFFIXES
            else "xml" if suffix in XML_SUFFIXES
            else "json" if suffix in JSON_SUFFIXES
            else "text"
        )
        return {
            "file": os.path.basename(path),
            "path": path,
            "material_kind": kind,
            "bytes": os.path.getsize(path),
            "sha256": sha256_file(path),
            "origin": mat.get("origin"),
        }
    text = mat.get("inline_text") or ""
    return {
        "file": "inline:case.json",
        "path": None,
        "material_kind": "inline_text",
        "bytes": len(text.encode("utf-8")),
        "sha256": sha256_text(text),
        "origin": mat.get("origin"),
    }


# --------------------------------------------------------------------------- #
# PDF backends
# --------------------------------------------------------------------------- #
def _blocks_from_fitz(path: str) -> dict:
    """Preferred backend: block geometry + font sizes in one pass."""
    import fitz  # type: ignore

    try:  # keep MuPDF's chatter off stderr; it is expected for damaged files
        fitz.TOOLS.mupdf_display_errors(False)
        fitz.TOOLS.mupdf_display_warnings(False)
    except Exception:  # noqa: BLE001 - older/newer bindings differ
        pass
    doc = fitz.open(path)
    pages = []
    for pno in range(doc.page_count):
        page = doc.load_page(pno)
        width = float(page.rect.width) or 1.0
        blocks = []
        images = []
        sizes: list[float] = []
        try:
            data = page.get_text("dict")
        except Exception:  # pragma: no cover - broken content streams
            data = {"blocks": []}
        for blk in data.get("blocks", []):
            if blk.get("type") != 0:
                bbox = blk.get("bbox") or (0, 0, 0, 0)
                images.append([round(float(v), 1) for v in bbox])
                continue
            line_texts = []
            block_sizes: list[float] = []
            bold = False
            for line in blk.get("lines", []):
                spans = [s for s in line.get("spans", []) if (s.get("text") or "").strip()]
                if spans:
                    line_texts.append(" ".join(s["text"].strip() for s in spans))
                for s in spans:
                    try:
                        block_sizes.append(float(s.get("size") or 0))
                    except (TypeError, ValueError):
                        pass
                    if int(s.get("flags") or 0) & 16:
                        bold = True
            if not line_texts:
                continue
            norm, info = normalise_block_text("\n".join(line_texts))
            if not norm:
                continue
            x0, y0, x1, y1 = (blk.get("bbox") or (0, 0, 0, 0))[:4]
            size = max(block_sizes) if block_sizes else 0.0
            sizes.extend(block_sizes)
            blocks.append(
                {
                    "x0": round(float(x0), 2), "y0": round(float(y0), 2),
                    "x1": round(float(x1), 2), "y1": round(float(y1), 2),
                    "text": norm, "block_type": 0, "norm": info,
                    "font_size": round(size, 2), "bold": bold,
                }
            )
        median = _median(sizes)
        pages.append({"page": pno + 1, "width": width, "blocks": blocks,
                      "images": images, "median_size": median})
    meta = doc.metadata or {}
    doc.close()
    return {"pages": pages, "meta": meta, "backend": "pymupdf"}


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def _blocks_from_pdfplumber(path: str) -> dict:
    import pdfplumber  # type: ignore

    pages = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            blocks = []
            for chunk in split_plain_paragraphs(text):
                norm, info = normalise_block_text(chunk)
                if not norm:
                    continue
                blocks.append({"x0": 0.0, "y0": 0.0, "x1": 0.0, "y1": 0.0, "text": norm,
                               "block_type": 0, "norm": info, "para": True})
            pages.append({"page": pno, "width": 1.0, "blocks": blocks, "images": [], "median_size": 0.0})
    return {"pages": pages, "meta": {}, "backend": "pdfplumber"}


LINE_END_RE = re.compile(r"[.!?:;][\"'”’)\]]?$")


def split_plain_paragraphs(text: str) -> list[str]:
    """Paragraph recovery for backends without layout information.

    Blank lines are the primary signal; when a backend emits no blank lines at all, a
    paragraph also ends at a line that closes a sentence while the next line starts a new
    one.  Without this the whole page becomes a single block and section/claim detection
    collapses (which is what happens on a pdfplumber/pypdf-only image).
    """
    chunks = [chunk for chunk in re.split(r"\n\s*\n+", text) if chunk.strip()]
    if len(chunks) > 1:
        return chunks
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    paragraphs: list[str] = []
    buffer: list[str] = []
    for index, line in enumerate(lines):
        buffer.append(line)
        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        ends_sentence = bool(LINE_END_RE.search(line)) and len(line.split()) >= 4
        starts_new = bool(next_line) and (next_line[0].isupper() or next_line[0].isdigit())
        if ends_sentence and starts_new:
            paragraphs.append(" ".join(buffer))
            buffer = []
    if buffer:
        paragraphs.append(" ".join(buffer))
    return paragraphs


def _blocks_from_pypdf(path: str) -> dict:
    from pypdf import PdfReader  # type: ignore

    reader = PdfReader(path)
    pages = []
    for pno, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        blocks = []
        for chunk in split_plain_paragraphs(text):
            norm, info = normalise_block_text(chunk)
            if not norm:
                continue
            blocks.append({"x0": 0.0, "y0": 0.0, "x1": 0.0, "y1": 0.0, "text": norm,
                           "block_type": 0, "norm": info, "para": True, "font_size": 0.0, "bold": False})
        pages.append({"page": pno, "width": 1.0, "blocks": blocks, "images": [], "median_size": 0.0})
    meta = {}
    try:
        meta = {k: str(v) for k, v in (reader.metadata or {}).items()}
    except Exception:  # pragma: no cover
        meta = {}
    return {"pages": pages, "meta": meta, "backend": "pypdf"}


def _blocks_from_pdftotext(path: str) -> dict:
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext not on PATH")
    out = subprocess.run(
        [exe, "-layout", "-enc", "UTF-8", path, "-"],
        capture_output=True, timeout=180, check=False,
    )
    if out.returncode != 0:
        raise RuntimeError(f"pdftotext exit {out.returncode}: {out.stderr[:200]!r}")
    text = out.stdout.decode("utf-8", "replace")
    pages = []
    for pno, page_text in enumerate(text.split("\f"), start=1):
        blocks = []
        for chunk in split_plain_paragraphs(page_text):
            norm, info = normalise_block_text(chunk)
            if not norm:
                continue
            blocks.append({"x0": 0.0, "y0": 0.0, "x1": 0.0, "y1": 0.0, "text": norm,
                           "block_type": 0, "norm": info, "para": True, "font_size": 0.0, "bold": False})
        if blocks or pno == 1:
            pages.append({"page": pno, "width": 1.0, "blocks": blocks, "images": [], "median_size": 0.0})
    return {"pages": pages, "meta": {}, "backend": "pdftotext"}


BACKENDS = [
    ("pymupdf", _blocks_from_fitz),
    ("pdfplumber", _blocks_from_pdfplumber),
    ("pypdf", _blocks_from_pypdf),
    ("pdftotext", _blocks_from_pdftotext),
    ("minipdf", lambda path: _blocks_from_minipdf(path)),
]


# --------------------------------------------------------------------------- #
# minipdf backend (standard library; last resort)
# --------------------------------------------------------------------------- #
def _join_line_runs(runs: list) -> tuple[str, float]:
    """Concatenate a line's runs, inserting a space only where the visual gap asks for one.

    Calibration (measured on a real arXiv PDF): intra-word gaps are 0–0.9 pt (often exactly 0,
    or negative from kerning), word spaces cluster at 1.9–2.7 pt for a 10 pt font.  A threshold
    of max(1.5, 0.14*size) separates the two clusters; negative gaps mean the runs overlap and
    must never introduce a space.
    """
    parts: list[str] = []
    prev = None
    for run in sorted(runs, key=lambda r: (r.x0, r.seq)):
        text = run.text or ""
        if not text.strip():
            prev = run if text.endswith(" ") else prev
            continue
        if prev is not None:
            gap = run.x0 - prev.x1
            size = max(6.0, min(float(getattr(run, "size", 10.0) or 10.0),
                                float(getattr(prev, "size", 10.0) or 10.0)))
            threshold = max(1.5, 0.14 * size)
            if gap > threshold and not parts[-1].endswith(" "):
                parts.append(" ")
        parts.append(text)
        prev = run
    return "".join(parts).strip(), max((getattr(r, "size", 0.0) or 0.0) for r in runs) if runs else 0.0


def _runs_to_lines(runs: list) -> list[dict]:
    groups: list[list] = []
    for run in sorted(runs, key=lambda r: ((r.y0 + r.y1) / 2.0, r.x0)):
        centre = (run.y0 + run.y1) / 2.0
        size = max(6.0, float(getattr(run, "size", 10.0) or 10.0))
        placed = False
        for group in reversed(groups[-6:]):
            ref = (group[0].y0 + group[0].y1) / 2.0
            if abs(centre - ref) <= 0.45 * size:
                group.append(run)
                placed = True
                break
        if not placed:
            groups.append([run])
    lines = []
    for group in groups:
        text, size = _join_line_runs(group)
        if not text:
            continue
        lines.append({
            "text": text,
            "x0": min(r.x0 for r in group), "x1": max(r.x1 for r in group),
            "y0": min(r.y0 for r in group), "y1": max(r.y1 for r in group),
            "size": size,
            "bold": any(int(getattr(r, "flags", 0) or 0) & 1 for r in group),
        })
    lines.sort(key=lambda line: (round(line["y0"], 1), line["x0"]))
    return lines


def _lines_to_blocks(lines: list[dict], page_width: float) -> list[dict]:
    """Group lines into paragraph blocks. Two-column pages are grouped per column."""
    if not lines:
        return []
    widths = sorted(line["x1"] - line["x0"] for line in lines)
    median_width = widths[len(widths) // 2] if widths else 0.0
    heights = sorted(max(1.0, line["y1"] - line["y0"]) for line in lines)
    median_height = heights[len(heights) // 2] if heights else 10.0

    def column_of(line: dict) -> int:
        if not page_width or page_width <= 1.0:
            return 0
        mid = page_width / 2.0
        return 0 if (line["x0"] + line["x1"]) / 2.0 <= mid else 1

    columns: dict[int, list[dict]] = {}
    for line in lines:
        columns.setdefault(column_of(line), []).append(line)

    blocks: list[dict] = []
    for column in sorted(columns):
        col_lines = sorted(columns[column], key=lambda line: (round(line["y0"], 1), line["x0"]))
        current: list[dict] = []

        def flush() -> None:
            if not current:
                return
            text = "\n".join(line["text"] for line in current)
            blocks.append({
                "x0": min(line["x0"] for line in current), "y0": min(line["y0"] for line in current),
                "x1": max(line["x1"] for line in current), "y1": max(line["y1"] for line in current),
                "text": text,
                "block_type": 0,
                "norm": {},
                "font_size": max(line["size"] for line in current),
                "bold": any(line["bold"] for line in current),
                "column": column,
            })
            current.clear()

        for line in col_lines:
            if not current:
                current.append(line)
                continue
            previous = current[-1]
            gap = line["y0"] - previous["y1"]
            sizes = sorted(item["size"] for item in lines)
            page_median = sizes[len(sizes) // 2] if sizes else line["size"]
            heading_line = line["size"] >= page_median + 1.0 and len(line["text"].split()) <= 12
            previous_heading = previous["size"] >= page_median + 1.0 and len(previous["text"].split()) <= 12
            previous_short = (previous["x1"] - previous["x0"]) < 0.78 * max(median_width, 1.0)
            sentence_end = bool(re.search(r"[.!?][\"'”’)\]]?$", previous["text"]))
            if previous_heading or heading_line or gap > 1.55 * median_height \
                    or (previous_short and sentence_end and gap > 0.35 * median_height):
                flush()
            current.append(line)
        flush()
    return blocks


def _blocks_from_minipdf(path: str) -> dict:
    """Standard-library fallback. Imported lazily so plain-text cases never touch it."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import pdfmini  # noqa: F401  (vendored copy of the pa06 minipdf parser)

    document = pdfmini.parse_document(path)
    pages = []
    for page in document.pages:
        runs = [run for run in page.runs if (run.text or "").strip()]
        lines = _runs_to_lines(runs)
        blocks = _lines_to_blocks(lines, float(page.width or 1.0))
        pages.append({
            "page": page.number,
            "width": float(page.width or 1.0),
            "blocks": blocks,
            "images": [[round(float(i.x0), 1), round(float(i.y0), 1), round(float(i.x1), 1),
                        round(float(i.y1), 1)] for i in (page.images or [])],
            "median_size": (lambda values: values[len(values) // 2] if values else 0.0)(
                sorted(float(r.size or 0.0) for r in runs)[:]),
        })
    if not pages:
        raise RuntimeError("minipdf found no page objects")
    return {"pages": pages, "meta": dict(document.metadata or {}), "backend": "minipdf"}


@contextlib.contextmanager
def _quiet_stderr():
    """Silence C-level library chatter while probing damaged files.

    Failures are still recorded in `backend_notes`; only the noise is suppressed, so
    the skill's own output stays readable for the agent and the reviewer.
    """
    try:
        saved = os.dup(2)
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 2)
    except (OSError, ValueError):  # pragma: no cover - unusual fd setups
        yield
        return
    try:
        yield
    finally:
        try:
            os.dup2(saved, 2)
            os.close(saved)
            os.close(devnull)
        except OSError:  # pragma: no cover
            pass


def extract_pdf(path: str, backend_notes: list[dict]) -> dict:
    """Probe backends in order; the first one that yields a usable text layer wins."""
    best: dict | None = None
    best_chars = -1
    errors: list[str] = []
    for name, fn in BACKENDS:
        try:
            with _quiet_stderr():
                result = fn(path)
        except Exception as exc:  # noqa: BLE001 - a backend failing is expected
            note = {"backend": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:240]}
            backend_notes.append(note)
            errors.append(f"{name}: {type(exc).__name__}: {exc}"[:160])
            continue
        n_blocks = sum(len(p["blocks"]) for p in result["pages"])
        n_chars = sum(len(b["text"]) for p in result["pages"] for b in p["blocks"])
        backend_notes.append({"backend": name, "ok": True, "blocks": n_blocks, "chars": n_chars})
        if n_chars > best_chars:
            result["backend"] = name
            best, best_chars = result, n_chars
        if n_chars >= 200:
            return result
    if best is not None:
        best["text_layer"] = "present" if best_chars >= 200 else "absent"
        return best
    return {"pages": [], "meta": {}, "backend": "none", "text_layer": "unreadable",
            "backend_errors": errors}


# --------------------------------------------------------------------------- #
# plain text / xml / json material
# --------------------------------------------------------------------------- #
def extract_text_material(text: str, material_kind: str) -> dict:
    """Plain text / XML / JSON material: blank lines separate paragraphs, headings split blocks."""
    pages = []
    blocks: list[dict] = []
    for chunk in re.split(r"\f|\n\s*\n+", text):
        lines = [line for line in chunk.split("\n")]
        buffer: list[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if _is_heading(stripped) and len(stripped.split()) <= 10:
                if buffer:
                    _push_text_block(blocks, "\n".join(buffer))
                    buffer = []
                _push_text_block(blocks, stripped)
                continue
            buffer.append(stripped)
        if buffer:
            _push_text_block(blocks, "\n".join(buffer))
    if not blocks and text.strip():
        _push_text_block(blocks, text)
    pages.append({"page": 1, "width": 1.0, "blocks": blocks, "images": [], "median_size": 0.0})
    return {"pages": pages, "meta": {}, "backend": f"plain:{material_kind}"}


def _push_text_block(blocks: list[dict], raw: str) -> None:
    norm, info = normalise_block_text(raw)
    if not norm:
        return
    blocks.append({"x0": 0.0, "y0": 0.0, "x1": 0.0, "y1": 0.0, "text": norm,
                   "block_type": 0, "norm": info, "para": True, "font_size": 0.0, "bold": False})


def xml_to_text(raw: str) -> str:
    """Flatten a JATS/XML/HTML document to readable lines, keeping paragraph order."""
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(raw)
        parts: list[str] = []
        for node in root.iter():
            tag = node.tag.split("}")[-1].lower()
            if tag in ("p", "title", "td", "th", "sec", "abstract", "caption", "label", "article-title"):
                text = "".join(node.itertext()).strip()
                if len(text) >= 2:
                    parts.append(text)
        if parts:
            return "\n\n".join(parts)
    except Exception:  # noqa: BLE001 - fall back to tag stripping
        pass
    stripped = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    stripped = re.sub(r"<style.*?</style>", " ", stripped, flags=re.S | re.I)
    stripped = re.sub(r"</(p|div|li|h\d|title|section)>", "\n\n", stripped, flags=re.I)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    import html as _html

    return _html.unescape(stripped)


def json_to_text(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw
    parts: list[str] = []

    def walk(node, key_path: str) -> None:
        if isinstance(node, str):
            if len(node.strip()) >= 24:
                parts.append(node.strip())
        elif isinstance(node, dict):
            for k, v in node.items():
                if k in ("output_contract", "outputContract"):
                    continue
                walk(v, f"{key_path}.{k}" if key_path else str(k))
        elif isinstance(node, list):
            for item in node:
                walk(item, key_path)

    walk(data, "")
    return "\n\n".join(parts) if parts else raw


# --------------------------------------------------------------------------- #
# reading order + block classification
# --------------------------------------------------------------------------- #
SECTION_NAMES = {
    "abstract": "abstract",
    "introduction": "introduction",
    "related work": "related_work",
    "background": "background",
    "method": "method", "methods": "method", "methodology": "method",
    "approach": "method", "materials and methods": "method",
    "experiment": "experiment", "experiments": "experiment",
    "experimental setup": "experiment", "setup": "experiment",
    "results": "results", "result": "results", "results and discussion": "results",
    "evaluation": "results", "analysis": "analysis", "discussion": "discussion",
    "conclusion": "conclusion", "conclusions": "conclusion",
    "conclusion and future work": "conclusion",
    "limitations": "limitations",
    "references": "references", "bibliography": "references",
    "acknowledgements": "acknowledgements", "acknowledgments": "acknowledgements",
    "appendix": "appendix", "supplementary material": "appendix",
}
HEADING_NUM_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+")
CAPTION_RE = re.compile(
    r"^\s*(figure|fig\.?|table|tab\.?|algorithm|listing|scheme)\s*([0-9]+[A-Za-z]?)\s*[:.\u2014-]", re.I)
CATEGORY_HINTS = (
    ("abstract", "abstract"), ("introduc", "introduction"), ("related", "related_work"),
    ("background", "background"), ("prior work", "related_work"),
    ("method", "method"), ("approach", "method"), ("architecture", "method"),
    ("model", "method"), ("implementation", "method"), ("training", "method"),
    ("setup", "experiment"), ("experimental", "experiment"), ("dataset", "experiment"),
    ("result", "results"), ("evaluat", "results"), ("performance", "results"),
    ("baseline", "results"), ("comparison", "results"), ("ablation", "analysis"),
    ("analysis", "analysis"), ("discussion", "discussion"), ("limitation", "limitations"),
    ("conclu", "conclusion"), ("future work", "conclusion"),
    ("reference", "references"), ("bibliograph", "references"),
    ("acknowledg", "acknowledgements"), ("appendix", "appendix"),
    ("supplement", "appendix"),
)


def _heading_key(text: str) -> str:
    collapsed = WS_RE.sub(" ", text.replace("\n", " ")).strip()
    return HEADING_NUM_RE.sub("", collapsed.strip().rstrip(":.").strip()).lower().strip()


HEADING_LEVEL2_RE = re.compile(r"^\s*\d+\.\d+")
HEADING_LEVEL1_RE = re.compile(r"^\s*(?:\d+\.?|[IVX]+\.)\s")


def _heading_level(text: str) -> int:
    collapsed = WS_RE.sub(" ", text.replace("\n", " ")).strip()
    if HEADING_LEVEL2_RE.match(collapsed):
        return 2
    if HEADING_LEVEL1_RE.match(collapsed):
        return 1
    return 1


def _digit_tokens(text: str) -> int:
    collapsed = HEADING_NUM_RE.sub("", WS_RE.sub(" ", text.replace("\n", " ")).strip())
    return sum(1 for tok in collapsed.split() if any(ch.isdigit() for ch in tok))


def _is_heading(text: str, size: float = 0.0, median: float = 0.0, bold: bool = False) -> bool:
    collapsed = WS_RE.sub(" ", text.replace("\n", " ")).strip()
    if not collapsed or len(collapsed) > 80 or len(collapsed.split()) > 10:
        return False
    key = _heading_key(text)
    if key in SECTION_NAMES:
        return True
    if _digit_tokens(text) >= 2:  # table header / numeric row, not a heading
        return False
    tokens = collapsed.split()
    caps_tokens = sum(1 for tok in tokens if tok.isupper() and len(tok) > 1)
    if caps_tokens >= 3:  # column labels such as "EN-DE EN-FR EN-DE EN-FR"
        return False
    if median and size and size >= median * 1.12 and len(tokens) <= 10:
        return True
    if bold and len(tokens) <= 6 and not collapsed.endswith((".", "?", "!", ",")):
        return True
    letters = [c for c in collapsed if c.isalpha()]
    if letters and len(collapsed) > 3:
        upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
        if upper_ratio > 0.75 and len(tokens) <= 8 and not collapsed.endswith("."):
            return True
    return False


STRONG_CATEGORIES = {"abstract", "references", "conclusion", "appendix", "introduction"}


def _category_of_heading(text: str, inherited: str) -> str:
    key = _heading_key(text)
    if key in SECTION_NAMES:
        return SECTION_NAMES[key]
    level = _heading_level(text)
    for hint, category in CATEGORY_HINTS:
        if hint in key:
            if level == 1 or category in STRONG_CATEGORIES:
                return category
            return inherited
    return inherited


def _repeat_keys(pages: list[dict]) -> set[str]:
    """Short strings that repeat on >=3 pages are headers/footers or page numbers."""
    from collections import Counter

    counter: Counter = Counter()
    for page in pages:
        seen = set()
        for block in page["blocks"]:
            collapsed = WS_RE.sub(" ", block["text"].replace("\n", " ")).strip()
            if len(collapsed.split()) > 12 or len(collapsed) > 90:
                continue
            key = re.sub(r"[^0-9a-z]", "", collapsed.lower())
            if not key or key in seen:
                continue
            seen.add(key)
            counter[key] += 1
    return {key for key, count in counter.items() if count >= 3}


def _column_of(block: dict, width: float) -> int:
    if not width or width <= 1.0:
        return 0
    mid = width / 2.0
    cx = (block["x0"] + block["x1"]) / 2.0
    spans_mid = block["x0"] < mid - 12 and block["x1"] > mid + 12
    if spans_mid:
        return 0
    return 0 if cx <= mid else 1


def _sort_reading_order(blocks: list[dict], width: float) -> list[dict]:
    if not blocks:
        return blocks
    if any(b.get("x1", 0) <= 1.0 for b in blocks):  # no geometry available
        return blocks
    left = [b for b in blocks if _column_of(b, width) == 0]
    right = [b for b in blocks if _column_of(b, width) == 1]
    two_column = len(left) >= 3 and len(right) >= 3
    if not two_column:
        return sorted(blocks, key=lambda b: (round(b["y0"], 1), b["x0"]))
    return sorted(left, key=lambda b: (round(b["y0"], 1), b["x0"])) + sorted(
        right, key=lambda b: (round(b["y0"], 1), b["x0"])
    )


NUMERIC_TOKEN_RE = re.compile(r"^[+\-−–]?[\d.,]+[%]?$")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
FOOTNOTE_RE = re.compile(r"^\s*[*∗†‡§¶¹²³⁴⁵⁶⁷⁸⁹]|equal contribution|corresponding author|"
                         r"^\s*(?:present address|now at)\b", re.I)


def _footnote_like(text: str) -> bool:
    if EMAIL_RE.search(text):
        return True
    if FOOTNOTE_RE.search(text) and len(text) < 400:
        return True
    if text.count("∗") + text.count("†") + text.count("‡") >= 2:
        return True
    return False


def _table_like(text: str) -> bool:
    tokens = text.split()
    if len(tokens) < 8:
        return False
    numeric = sum(1 for t in tokens if NUMERIC_TOKEN_RE.match(t.strip("()[],;")))
    return numeric / len(tokens) >= 0.34


def build_document(materials: list[dict], backend_notes: list[dict] | None = None) -> dict:
    """Extract one material into a page/block/sentence index."""
    backend_notes = [] if backend_notes is None else backend_notes
    doc = {
        "material": None,
        "pages": [],
        "blocks": [],
        "backend": "none",
        "text_layer": "unknown",
        "warnings": [],
        "backend_probes": backend_notes,
        "pdf_meta": {},
    }
    if not materials:
        doc["text_layer"] = "absent"
        doc["warnings"].append("no material found next to case.json")
        return doc

    primary = materials[0]
    doc["material"] = material_meta(primary)
    doc["extra_materials"] = [material_meta(m) for m in materials[1:]]

    if primary.get("inline_text"):
        raw = primary["inline_text"]
        extracted = extract_text_material(raw, "inline_text")
    else:
        path = primary["path"]
        kind = doc["material"]["material_kind"]
        if kind == "pdf":
            extracted = extract_pdf(path, backend_notes)
        else:
            with open(path, "rb") as fh:
                blob = fh.read()
            raw = blob.decode("utf-8", "replace")
            if kind == "xml":
                extracted = extract_text_material(xml_to_text(raw), "xml")
            elif kind == "json":
                extracted = extract_text_material(json_to_text(raw), "json")
            else:
                extracted = extract_text_material(raw, "text")

    doc["backend"] = extracted.get("backend", "none")
    doc["pdf_meta"] = extracted.get("meta") or {}
    pages = extracted.get("pages") or []
    repeat_keys = _repeat_keys(pages)

    block_id = 0
    section = "front_matter"
    category = "front_matter"
    in_references = False
    dropped: list[dict] = []
    for page in pages:
        ordered = _sort_reading_order(page["blocks"], page.get("width", 1.0))
        median = float(page.get("median_size") or 0.0)
        per_page = 0
        for block in ordered:
            text = block["text"]
            collapsed = WS_RE.sub(" ", text.replace("\n", " ")).strip()
            if PLACEHOLDER_RE.match(collapsed):
                dropped.append({"page": page["page"], "reason": "placeholder", "text": collapsed[:40]})
                continue
            key = re.sub(r"[^0-9a-z]", "", collapsed.lower())
            header_footer = bool(key) and key in repeat_keys and len(collapsed.split()) <= 12
            page_number = bool(re.fullmatch(r"[ivxlcdm]{1,6}|\d{1,3}", collapsed, re.I))
            heading = (not header_footer) and _is_heading(
                text, size=block.get("font_size") or 0.0, median=median, bold=bool(block.get("bold"))
            )
            caption = bool(CAPTION_RE.match(collapsed))
            table_like = _table_like(collapsed)
            if heading:
                matched = SECTION_NAMES.get(_heading_key(text))
                category = _category_of_heading(text, category)
                section = _heading_key(text) or section
                if matched == "references":
                    in_references = True
            per_page += 1
            block_id += 1
            if header_footer or page_number:
                kind = "header_footer"
            elif in_references:
                kind = "reference"
            elif caption:
                kind = "caption"
            elif _footnote_like(collapsed) and len(collapsed) < 400:
                kind = "footnote"
            elif table_like:
                kind = "table"
            elif heading:
                kind = "heading"
            else:
                kind = "body"
            doc["blocks"].append(
                {
                    "block_id": block_id,
                    "page": page["page"],
                    "index_in_page": per_page,
                    "locator_base": f"p{page['page']}:b{per_page}",
                    "text": collapsed,
                    "section": section,
                    "section_category": category,
                    "kind": kind,
                    "font_size": block.get("font_size") or 0.0,
                    "x0": block.get("x0"), "y0": block.get("y0"),
                    "x1": block.get("x1"), "y1": block.get("y1"),
                }
            )
        doc["pages"].append({"page": page["page"], "blocks": per_page,
                             "images": len(page.get("images") or [])})
    doc["dropped_blocks"] = dropped
    if not any(block["kind"] == "heading" for block in doc["blocks"]):
        # no section structure (plain text material): front matter is the body
        for block in doc["blocks"]:
            if block["section_category"] == "front_matter":
                block["section_category"] = "unspecified"
                block["section"] = "unspecified"

    # document level signals used by honest degradation
    total_chars = sum(len(b["text"]) for b in doc["blocks"])
    doc["total_chars"] = total_chars
    doc["backend_errors"] = extracted.get("backend_errors") or []
    if doc["material"]["material_kind"] == "pdf":
        if extracted.get("text_layer") == "unreadable":
            doc["text_layer"] = "unreadable"
            reasons = "; ".join(doc["backend_errors"][:5]) or "no backend produced page objects"
            doc["warnings"].append(
                "no available PDF backend could read the material (" + reasons + ")"
            )
        elif total_chars < 200:
            doc["text_layer"] = "absent"
            doc["warnings"].append(
                "the PDF opened but yielded almost no text: scanned image, vector-outlined text, "
                "or a font whose encoding has no Unicode mapping (ToUnicode)"
            )
        else:
            doc["text_layer"] = "present"
    else:
        doc["text_layer"] = "present" if total_chars else "absent"
    if not doc["blocks"]:
        doc["warnings"].append("no blocks could be extracted")
    return doc


# --------------------------------------------------------------------------- #
# sentence segmentation
# --------------------------------------------------------------------------- #
ABBREV = {
    "al", "e.g", "i.e", "fig", "figs", "eq", "eqs", "sec", "secs", "vs", "cf", "approx",
    "no", "nos", "ref", "refs", "dr", "mr", "mrs", "ms", "prof", "resp", "etc", "tab",
    "ca", "est", "min", "max", "avg", "std", "s.d", "s.e", "spp", "ed", "eds", "vol",
    "pp", "p", "ch", "chap", "app", "appx", "supp", "figs", "resp", "dept", "univ",
}
SENT_END_RE = re.compile(r"[.!?][\"'”’)\]]?(?=\s+[A-Z0-9(\[\"“‘])")


def split_sentences(text: str) -> list[tuple[int, int, str]]:
    """Return [(start, end, sentence)] with offsets into `text`."""
    spans: list[tuple[int, int]] = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ".!?":
            # candidate boundary
            j = i
            while j + 1 < n and text[j + 1] in "\"'”’)]":
                j += 1
            k = j + 1
            if k >= n or text[k].isspace():
                nxt = k
                while nxt < n and text[nxt].isspace():
                    nxt += 1
                boundary = True
                if nxt < n and not (text[nxt].isupper() or text[nxt].isdigit() or text[nxt] in "([\"“"):
                    boundary = False
                # abbreviation / initial guard
                word = re.search(r"([A-Za-z][A-Za-z.\-]*)$", text[start:i])
                if word:
                    w = word.group(1).lower().strip(".")
                    if w in ABBREV:
                        boundary = False
                    if len(w) == 1 and text[i] == ".":
                        boundary = False
                if text[i] == "." and i > 0 and text[i - 1].isdigit() and i + 1 < n and text[i + 1].isdigit():
                    boundary = False
                if boundary:
                    spans.append((start, j + 1))
                    start = nxt
                    i = nxt
                    continue
        i += 1
    if start < n:
        spans.append((start, n))
    out = []
    for s, e in spans:
        piece = text[s:e].strip()
        if not piece:
            continue
        lead = text[s:e].index(piece[0])
        out.append((s + lead, s + lead + len(piece), piece))
    return out


SENT_ID_RE = re.compile(r"^p(\d+):b(\d+):s(\d+)$")


def sentence_index(doc: dict) -> dict:
    """Attach sentences to blocks and build a global index keyed by sentence id."""
    index: dict[str, dict] = {}
    for block in doc["blocks"]:
        if block["kind"] in ("reference", "heading", "header_footer", "footnote"):
            block["sentences"] = []
            continue
        sents = []
        for si, (s, e, piece) in enumerate(split_sentences(block["text"]), start=1):
            sid = f"{block['locator_base']}:s{si}"
            sents.append({"sid": sid, "start": s, "end": e, "text": piece})
            index[sid] = {
                "sid": sid,
                "block_id": block["block_id"],
                "page": block["page"],
                "section": block["section"],
                "section_category": block["section_category"],
                "kind": block["kind"],
                "text": piece,
                "start": s,
                "end": e,
                "locator": f"{block['locator_base']}:c{s}-{e}",
                "block_text": block["text"],
            }
        block["sentences"] = sents
    doc["sentence_index"] = index
    return doc


# --------------------------------------------------------------------------- #
# source metadata (never invented)
# --------------------------------------------------------------------------- #
ARXIV_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(?:v(\d+))?", re.I)
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)")
YEAR_RES = [
    re.compile(r"(?:©|\(c\)|copyright)\s*(\d{4})", re.I),
    re.compile(r"\b(19|20)\d{2}\b"),
]
MONTH_YEAR_RE = re.compile(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{4})\b", re.I)


def _page1_text(doc: dict) -> str:
    return "\n".join(b["text"] for b in doc["blocks"] if b["page"] == 1)


def _guess_title(doc: dict) -> tuple[str | None, str]:
    """Title = the largest-font multi-word block on page 1 (arXiv banners excluded)."""
    page1 = [b for b in doc["blocks"] if b["page"] == 1 and b["kind"] in ("body", "heading")]
    best = None
    for block in page1:
        text = block["text"].strip()
        words = text.split()
        if not (3 <= len(words) <= 30) or len(text) > 220:
            continue
        if ARXIV_RE.match(text) or "@" in text or "cs." in text:
            continue
        candidate = (block.get("font_size") or 0.0, -block["block_id"], text)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    if best:
        title = re.sub(r"^\s*(?:research|original|review|brief)\s+(?:article|communication|report)\s+", "",
                       best[2], flags=re.I).strip()
        return title, "page1_largest_font"
    meta_title = (doc.get("pdf_meta") or {}).get("title") or ""
    if isinstance(meta_title, str) and len(meta_title.strip()) >= 8 and \
            meta_title.strip().lower() not in {"untitled", "microsoft word", "title"}:
        return meta_title.strip(), "pdf_metadata_title"
    return None, "not_found"


AFFILIATION_RE = re.compile(r"(?:university|institute|department|dept\.?|laboratory|college|school|"
                            r"research|inc\.?|corp\.?|ltd\.?|gmbh|hospital|@|google|microsoft|"
                            r"facebook|amazon|deepmind|openai|nvidia|ibm|alibaba|tencent|baidu|"
                            r"laboratories|academy|centre|center|faculty)", re.I)
AFFILIATION_STOP = {"google", "brain", "research", "university", "institute", "department",
                    "laboratory", "college", "school", "inc", "corp", "ltd", "hospital",
                    "microsoft", "facebook", "amazon", "deepmind", "openai", "nvidia", "ibm",
                    "artificial", "intelligence", "language", "learning", "systems", "science",
                    "sciences", "engineering", "computer", "computing", "academy", "centre",
                    "center", "faculty", "team", "group", "labs", "lab", "ai", "cs", "usa", "uk",
                    "report", "technical", "preprint", "draft", "note", "notes", "article",
                    "review", "abstract", "summary", "version", "manuscript", "supplement"}
NAME_BIGRAM_RE = re.compile(
    r"[A-Z][a-z]+(?:-[A-Z][a-z]+)?(?:\s+[A-Z]\.)?\s+[A-Z][a-z]+(?:-[A-Z][a-z]+)?")
SECTION_WORDS = {"abstract", "introduction", "background", "related", "work", "method",
                 "methods", "results", "discussion", "conclusion", "conclusions", "references",
                 "acknowledgements", "acknowledgments", "keywords", "appendix", "contents"}


def _names_from_line(text: str, min_names: int = 1) -> list[str]:
    """Names up to the first affiliation marker; nothing after it is treated as a name.

    A line only counts as an author line when the name-like tokens dominate it: this is
    what stops a subtitle ("Technical Report") or a section heading from being read as
    an author.  When in doubt the function returns [] — an absent author is honest, an
    invented one is not.
    """
    cut = len(text)
    marker = AFFILIATION_RE.search(text)
    if marker:
        cut = marker.start()
    head = text[:cut]
    if not head.strip():
        return []
    names: list[str] = []
    for part in re.split(r",|;| and | & ", head):
        candidate = part.strip(" .*†‡§¶1234567890")
        candidate = re.sub(r"[{}]", "", candidate).strip()
        if not candidate or len(candidate.split()) > 4:
            continue
        if NAME_BIGRAM_RE.fullmatch(candidate) and not _titlecase_stop(candidate):
            names.append(candidate)
    if not names:
        for match in NAME_BIGRAM_RE.finditer(head):
            candidate = match.group(0)
            if not _titlecase_stop(candidate):
                names.append(candidate)
    names = list(dict.fromkeys(names))
    if len(names) < min_names:
        return []
    # the head must be mostly names, not prose that happens to contain two Title-Case words
    head_words = [word for word in head.split() if word.strip(".,;:-") ]
    name_words = sum(len(name.split()) for name in names)
    if head_words and name_words / len(head_words) < 0.5:
        return []
    return names


def _titlecase_stop(candidate: str) -> bool:
    low_words = {word.lower().strip(".") for word in candidate.split()}
    if low_words & SECTION_WORDS:
        return True
    return any(word in AFFILIATION_STOP for word in low_words)


def _permissive_names(text: str) -> list[str]:
    """Every name-shaped token before the first affiliation marker (used for gap detection)."""
    cut = len(text)
    marker = AFFILIATION_RE.search(text)
    if marker:
        cut = marker.start()
    head = text[:cut]
    names = []
    for part in re.split(r",|;| and | & ", head):
        candidate = re.sub(r"[{}]", "", part.strip(" .*†‡§¶1234567890")).strip()
        if candidate and NAME_BIGRAM_RE.fullmatch(candidate) and not _titlecase_stop(candidate):
            names.append(candidate)
    for match in NAME_BIGRAM_RE.finditer(head):
        candidate = match.group(0)
        if not _titlecase_stop(candidate):
            names.append(candidate)
    return list(dict.fromkeys(names))


def _guess_authors(doc: dict, title: str | None) -> tuple[list[str], str]:
    """Only return authors we can read off the page; otherwise return [] honestly."""
    page1_blocks = [b for b in doc["blocks"] if b["page"] == 1]
    if not page1_blocks:
        return [], "not_found"
    title_words = {word.lower().strip(".,?:;") for word in (title or "").split()}
    start_index = 0
    if title:
        for index, block in enumerate(page1_blocks):
            if block["text"].strip().startswith(title[:40]) or title[:40] in block["text"]:
                start_index = index + 1
                break
    names: list[str] = []
    used_blocks = 0
    for block in page1_blocks[start_index:start_index + 16]:
        text = block["text"].strip()
        low = text.lower()
        if used_blocks >= 8 or low.startswith(("introduction", "keywords", "1 introduction")):
            break
        if block["kind"] in ("caption", "table"):
            continue
        if len(text) > 400 or len(text.split()) > 30 or text.rstrip().endswith((".", "?", "!")):
            continue
        looks_like_author_block = bool(EMAIL_RE.search(text) or AFFILIATION_RE.search(text))
        found = _names_from_line(text, min_names=1 if looks_like_author_block else 2)
        found = [name for name in found
                 if not any(word.lower() in title_words for word in name.split())]
        if found:
            names.extend(found)
            used_blocks += 1
        elif AFFILIATION_RE.search(text):
            break
        else:
            used_blocks += 1
    names = list(dict.fromkeys(names))
    if not names:
        return [], "authors_unparsed"
    return names[:12], "page1_author_line_before_affiliation"


def _guess_year(doc: dict) -> tuple[int | None, str, list[dict]]:
    """Collect year signals with provenance; only date-like contexts may set the year.

    Bare four-digit tokens are everywhere on a paper's first page (references, page
    numbers, licence years).  A token only counts when it sits in a date context, so the
    skill reports nothing rather than a plausible-but-wrong year.
    """
    page1 = _page1_text(doc)
    candidates: list[dict] = []

    for match in re.finditer(r"(?:©|\(c\)|copyright)\s*(\d{4})", page1, re.I):
        candidates.append({"year": int(match.group(1)), "source": "copyright_marker", "priority": 0})
    for match in re.finditer(r"\(([A-Z][A-Za-z]{1,12})[ -](\d{4})\)", page1):
        candidates.append({"year": int(match.group(2)), "source": f"venue_year:{match.group(1)}", "priority": 1})
    for match in MONTH_YEAR_RE.finditer(page1):
        candidates.append({"year": int(match.group(3)), "source": "page1_month_year", "priority": 2})
    date_context = re.compile(
        r"(?:published|received|accepted|revised|submitted|released|updated|version|v\d|camera[- ]ready|"
        r"proceedings|conference|journal|preprint|©|\(c\)|copyright)[^\n]{0,40}?\b(19\d{2}|20\d{2})\b", re.I)
    for match in date_context.finditer(page1):
        candidates.append({"year": int(match.group(1)), "source": "page1_date_context", "priority": 3})
    created = str((doc.get("pdf_meta") or {}).get("creationDate") or "")
    match = re.search(r"(19\d{2}|20\d{2})", created)
    if match:
        candidates.append({"year": int(match.group(1)), "source": "pdf_creation_date", "priority": 4})

    valid = [c for c in candidates if 1900 <= c["year"] <= 2100]
    if not valid:
        return None, "not_found", []
    valid.sort(key=lambda c: (c["priority"], c["year"]))
    chosen = valid[0]
    seen, unique = set(), []
    for item in valid:
        if item["year"] in seen:
            continue
        seen.add(item["year"])
        unique.append(item)
    method = chosen["source"] if len(unique) == 1 else f"{chosen['source']} (conflicting years present)"
    return chosen["year"], method, unique[:4]


def _guess_identifier(doc: dict) -> tuple[dict | None, str]:
    text = _page1_text(doc) + "\n" + (doc.get("pdf_meta", {}).get("subject") or "")
    m = ARXIV_RE.search(text)
    if m:
        return {"scheme": "arxiv", "value": m.group(1), "version": m.group(2) or None}, "regex_arxiv"
    m = DOI_RE.search(text)
    if m:
        return {"scheme": "doi", "value": m.group(1).rstrip(".,;)")}, "regex_doi"
    return None, "not_found"


def _guess_venue(doc: dict) -> tuple[str | None, str]:
    page1 = _page1_text(doc)
    for paragraph in page1.split("\n"):
        low = paragraph.lower()
        for marker in ("published as", "in proceedings of", "to appear in", "journal of", "conference on"):
            if marker in low:
                snippet = paragraph.strip()
                if 10 <= len(snippet) <= 200:
                    return snippet, "page1_marker"
    return None, "not_found"


def build_source(doc: dict, case: dict, material: dict | None) -> dict:
    """Source metadata with per-field provenance; unknown stays null."""
    material = material or doc.get("material") or {}
    title, title_method = _guess_title(doc)
    authors, authors_method = _guess_authors(doc, title)
    year, year_method, year_candidates = _guess_year(doc)
    identifier, identifier_method = _guess_identifier(doc)
    venue, venue_method = _guess_venue(doc)

    # a case.json that names the paper overrides extraction, and says so
    overrides = {}
    if isinstance(case, dict):
        for key in ("title", "paper_title"):
            if isinstance(case.get(key), str) and case[key].strip():
                title, title_method = case[key].strip(), f"case.json:{key}"
                overrides["title"] = title_method
        for key in ("authors", "author"):
            value = case.get(key)
            if isinstance(value, str) and value.strip():
                authors, authors_method = [value.strip()], f"case.json:{key}"
                overrides["authors"] = authors_method
            elif isinstance(value, list) and all(isinstance(a, str) for a in value) and value:
                authors, authors_method = [a.strip() for a in value], f"case.json:{key}"
                overrides["authors"] = authors_method
        for key in ("year", "published_year", "publication_year"):
            value = case.get(key)
            if isinstance(value, (int, str)) and str(value).strip().isdigit():
                year, year_method = int(str(value).strip()), f"case.json:{key}"
                year_candidates = [{"year": year, "source": year_method, "priority": 0}]
                overrides["year"] = year_method
        for key in ("doi", "identifier"):
            if isinstance(case.get(key), str) and case[key].strip():
                scheme = "doi" if case[key].strip().lower().startswith("10.") else "identifier"
                identifier = {"scheme": scheme, "value": case[key].strip()}
                identifier_method = f"case.json:{key}"
                overrides["identifier"] = identifier_method

    unresolved = []
    if not title:
        unresolved.append("title")
    if not authors:
        unresolved.append("authors")
    if year is None:
        unresolved.append("year")
    if not identifier:
        unresolved.append("identifier")
    if not venue:
        unresolved.append("venue")

    verified = {}
    page1 = _page1_text(doc)
    if authors and page1:
        verified["authors_in_page1"] = all(a.split()[-1] in page1 for a in authors)
    if year and page1:
        verified["year_in_page1"] = str(year) in page1
    if identifier and page1:
        verified["identifier_in_page1"] = identifier["value"] in page1

    # names that were visible on page 1 but not recorded (author-count gap the caller reports)
    seen: list[str] = []
    if not overrides.get("authors"):
        for block in [b for b in doc.get("blocks") or [] if b.get("page") == 1][:12]:
            if block.get("kind") in ("caption", "table", "heading"):
                continue  # headings/titles are not author lines
            text = block.get("text") or ""
            if title and text.strip().startswith(title[:40]):
                continue
            seen.extend(_permissive_names(text))
        seen = list(dict.fromkeys(seen))
        for name in authors:
            if name in seen:
                seen.remove(name)

    return {
        "file": material.get("file"),
        "sha256": material.get("sha256"),
        "bytes": material.get("bytes"),
        "material_kind": material.get("material_kind"),
        "pages": len(doc.get("pages") or []),
        "title": title,
        "authors": authors,
        "authors_seen_but_not_recorded": seen,
        "year": year,
        "year_candidates": year_candidates,
        "venue": venue,
        "identifier": identifier,
        "extraction_method": {
            "title": title_method,
            "authors": authors_method,
            "year": year_method,
            "venue": venue_method,
            "identifier": identifier_method,
        },
        "verified_from_text": verified,
        "unresolved_fields": unresolved,
        "note": "fields come only from the material or case.json; unresolved fields stay null",
    }


# --------------------------------------------------------------------------- #
# case loading
# --------------------------------------------------------------------------- #
def load_case(case_path: str) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    try:
        with open(case_path, "rb") as fh:
            blob = fh.read()
    except OSError as exc:
        return {}, [f"cannot read case.json: {exc}"]
    if not blob.strip():
        return {}, ["case.json is empty"]
    text = blob.decode("utf-8-sig", "replace")
    try:
        case = json.loads(text)
    except json.JSONDecodeError as exc:
        warnings.append(f"case.json is not valid JSON ({exc.msg} at line {exc.lineno}); parsed key=value fallback")
        case = {}
        for line in text.splitlines():
            m = re.match(r'\s*"?([A-Za-z0-9_]+)"?\s*[:=]\s*(.+?)\s*$', line)
            if m:
                case[m.group(1)] = m.group(2).strip().strip('"')
        return case, warnings
    if isinstance(case, list):
        warnings.append("case.json is a JSON list; wrapped as {'materials': [...]}")
        case = {"materials": case}
    if not isinstance(case, dict):
        return {}, ["case.json did not contain an object"]
    return case, warnings


def find_case_file(argv_path: str | None) -> str | None:
    """Locate the case file. The documented path is /input/case.json, but a sandbox may
    expose neither /input nor /app, so every plausible location is tried before giving up."""
    if argv_path and os.path.isfile(argv_path):
        return os.path.abspath(argv_path)
    env_path = os.environ.get("PA09_CASE") or os.environ.get("DSH_CASE")
    if env_path and os.path.isfile(env_path):
        return os.path.abspath(env_path)
    cwd = os.getcwd()
    candidates = [
        "/input/case.json",
        "/app/input/case.json",
        os.path.join(cwd, "case.json"),
        os.path.join(cwd, "input", "case.json"),
        os.path.join(cwd, "..", "input", "case.json"),
        os.path.join(cwd, "..", "..", "input", "case.json"),
        os.path.join(cwd, "app", "input", "case.json"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def read_task_md(case_path: str | None) -> dict:
    """`/input/task.md` is the other runtime input. It may carry the contract when case.json does not."""
    candidates = []
    if case_path:
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(case_path)), "task.md"))
    candidates.extend(["/input/task.md", os.path.join(os.getcwd(), "task.md"),
                       os.path.join(os.getcwd(), "input", "task.md")])
    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, "rb") as fh:
                    blob = fh.read()
            except OSError:
                continue
            return {"path": os.path.abspath(path), "bytes": len(blob),
                    "sha256": sha256_bytes(blob),
                    "text": blob.decode("utf-8-sig", "replace")}
    return {"path": None, "text": ""}


def contract_from_task_md(text: str) -> dict | None:
    """Look for a declared output contract inside task.md (fenced JSON block or a JSON object)."""
    if not text:
        return None
    for block in re.findall(r"```(?:json|jsonc)?\s*(.*?)```", text, re.S):
        parsed = _try_json(block)
        if isinstance(parsed, dict):
            for key in ("output_contract", "outputContract"):
                if isinstance(parsed.get(key), (dict, list)):
                    return parsed[key]
            if any(key in parsed for key in ("fields", "properties")):
                return parsed
    start = text.find('"output_contract"')
    if start >= 0:
        brace = text.find("{", start)
        chunk = _balanced_object(text, brace) if brace >= 0 else None
        parsed = _try_json(chunk) if chunk else None
        if isinstance(parsed, dict):
            return parsed
    return None


def _try_json(blob: str):
    try:
        return json.loads(blob)
    except (json.JSONDecodeError, TypeError):
        return None


def _balanced_object(text: str, start: int) -> str | None:
    if start < 0 or start >= len(text) or text[start] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def emit_json(path: str, payload) -> None:
    """Write JSON atomically. allow_nan=False: `NaN`/`Infinity` are not valid JSON."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=False, allow_nan=False)
        fh.write("\n")
    os.replace(tmp, path)


def emit_jsonl(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    os.replace(tmp, path)


if __name__ == "__main__":  # tiny smoke test: python3 nlib.py <case.json>
    cp = find_case_file(sys.argv[1] if len(sys.argv) > 1 else None)
    if not cp:
        print("no case.json found", file=sys.stderr)
        raise SystemExit(2)
    case, warns = load_case(cp)
    mats, disc = discover_material(cp, case)
    notes: list[dict] = []
    doc = build_document(mats, notes)
    sentence_index(doc)
    print(json.dumps({"materials": [material_meta(m) for m in mats], "backend": doc["backend"],
                      "blocks": len(doc["blocks"]), "chars": doc["total_chars"],
                      "text_layer": doc["text_layer"], "warnings": warns + doc["warnings"],
                      "probes": notes}, ensure_ascii=False, indent=2)[:4000])
