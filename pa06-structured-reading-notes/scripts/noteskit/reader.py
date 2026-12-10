"""reader.py — material -> blocks/sections/metadata with `p<page>:b<block>` locators.

One file replaces the former model/backends/layout/structure/textdoc modules.  It
reads a PDF with whichever library is importable (PyMuPDF, then pdfplumber, then
pypdf) or a plain-text material, orders lines into reading order (two-column aware),
groups them into paragraph blocks, and keeps the paper's own heading structure so the
notes can be aligned to it.  No third-party import happens at module level and no
network or OCR is used: a material that cannot be read returns an honest error.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
    "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ", "\u200a": " ",
    "\u200b": "", "\u00ad": "",
}
KNOWN_TOP = {
    "abstract", "summary", "introduction", "related work", "background", "method",
    "methods", "approach", "experiments", "experiment", "evaluation", "results",
    "discussion", "conclusion", "conclusions", "limitations", "future work",
    "references", "bibliography", "appendix", "acknowledgments", "acknowledgements",
    "摘要", "引言", "前言", "相关工作", "背景", "方法", "实验", "结果", "讨论",
    "结论", "局限", "未来工作", "参考文献", "致谢",
}
REFERENCE_TITLES = {"references", "bibliography", "works cited", "literature cited"}
APPENDIX_TITLES = {"appendix", "appendices", "acknowledgments", "acknowledgements",
                   "supplementary material", "supplementary materials",
                   "author contributions", "funding", "conflict of interest"}
SECTION_NUM_RE = re.compile(r"^\s*((?:\d+|[A-Z])(?:\.\d+)*)\.?\s+(\S.*)$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
AFFILIATION_RE = re.compile(
    r"(?i)universit|department|institute|college|laborator|inc\.|corp\.|school|"
    r"research|center|centre|academy|@"
)


def norm_space(text: str) -> str:
    if not text:
        return ""
    for src, dst in LIGATURES.items():
        if src in text:
            text = text.replace(src, dst)
    return re.sub(r"\s+", " ", text).strip()


def match_norm(text: str) -> str:
    if not text:
        return ""
    out = []
    for ch in text:
        out.append(LIGATURES.get(ch, ch))
    text = "".join(out)
    text = text.replace("\u2212", "-").replace("\u2010", "-").replace("\u2011", "-")
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def parse_locator(text: Any) -> Optional[Dict[str, int]]:
    if not isinstance(text, str):
        return None
    match = re.match(r"^p(\d+):b(\d+)$", text.strip())
    if not match:
        return None
    return {"page": int(match.group(1)), "block": int(match.group(2))}


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except Exception:
        return default


def write_json(path: str, data: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(tmp, path)


def write_text(path: str, text: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def _page_from_lines(number: int, width: float, height: float, lines: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"number": number, "width": width, "height": height, "lines": lines}


def _push_line(lines: List[Dict[str, Any]], text: str, x0: float, y0: float, x1: float, y1: float,
               size: float, bold: bool = False) -> None:
    text = norm_space(text)
    if not text:
        return
    lines.append({"text": text, "x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1),
                  "size": float(size or 10.0), "bold": bool(bold)})


def _read_fitz(path: str, max_pages: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    import fitz

    handle = fitz.open(path)
    try:
        if handle.needs_pass:
            return [], {}, "encrypted PDF: a password is required"
        pages: List[Dict[str, Any]] = []
        count = handle.page_count if not max_pages else min(handle.page_count, max_pages)
        for index in range(count):
            page = handle[index]
            lines: List[Dict[str, Any]] = []
            for block in page.get_text("dict").get("blocks", []):
                if block.get("type", 0) != 0:
                    continue
                for line in block.get("lines", []):
                    spans = [span for span in line.get("spans", []) if (span.get("text") or "").strip()]
                    if not spans:
                        continue
                    segments: List[Dict[str, Any]] = []
                    for span in spans:
                        box = span.get("bbox") or (0, 0, 0, 0)
                        size = float(span.get("size") or 10.0)
                        flags = int(span.get("flags") or 0)
                        if segments:
                            previous = segments[-1]
                            gap = float(box[0]) - previous["x1"]
                            if gap <= max(1.2 * size, 8.0):
                                joiner = " " if gap > 0.2 * size else ""
                                previous["text"] += joiner + (span.get("text") or "")
                                previous["x1"] = max(previous["x1"], float(box[2]))
                                previous["y1"] = max(previous["y1"], float(box[3]))
                                previous["size"] = max(previous["size"], size)
                                previous["bold"] = previous["bold"] or bool(flags & 16)
                                continue
                        segments.append({"text": span.get("text") or "", "x0": float(box[0]),
                                         "y0": float(box[1]), "x1": float(box[2]), "y1": float(box[3]),
                                         "size": size, "bold": bool(flags & 16)})
                    for segment in segments:
                        _push_line(lines, segment["text"], segment["x0"], segment["y0"],
                                   segment["x1"], segment["y1"], segment["size"], segment["bold"])
            pages.append(_page_from_lines(index + 1, float(page.rect.width), float(page.rect.height), lines))
        return pages, {k: v for k, v in (handle.metadata or {}).items() if v}, ""
    finally:
        try:
            handle.close()
        except Exception:
            pass


def _read_pdfplumber(path: str, max_pages: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    import pdfplumber

    pages: List[Dict[str, Any]] = []
    with pdfplumber.open(path) as handle:
        source = handle.pages if not max_pages else handle.pages[:max_pages]
        for index, page in enumerate(source):
            lines: List[Dict[str, Any]] = []
            rows: Dict[int, List[Dict[str, Any]]] = {}
            for char in page.chars:
                if not (char.get("text") or "").strip():
                    continue
                rows.setdefault(int(float(char["top"]) / 2.0), []).append(char)
            for row in sorted(rows):
                chars = sorted(rows[row], key=lambda item: float(item["x0"]))
                segment: List[Dict[str, Any]] = []
                for char in chars:
                    size = float(char.get("size") or 10.0)
                    if segment and float(char["x0"]) - float(segment[-1]["x1"]) > max(0.9 * size, 6.0):
                        _push_chars(lines, segment)
                        segment = []
                    segment.append(char)
                if segment:
                    _push_chars(lines, segment)
            pages.append(_page_from_lines(index + 1, float(page.width), float(page.height), lines))
    return pages, {}, ""


def _push_chars(lines: List[Dict[str, Any]], chars: List[Dict[str, Any]]) -> None:
    text = "".join(char["text"] for char in chars)
    x0 = float(chars[0]["x0"])
    x1 = float(chars[-1]["x1"])
    top = min(float(char["top"]) for char in chars)
    size = max(float(char.get("size") or 10.0) for char in chars)
    bold = any("bold" in str(char.get("fontname") or "").lower() for char in chars)
    _push_line(lines, text, x0, top, x1, top + size, size, bold)


def _read_pypdf(path: str, max_pages: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if getattr(reader, "is_encrypted", False):
        try:
            if not reader.decrypt(""):
                return [], {}, "encrypted PDF: a password is required"
        except Exception:
            return [], {}, "encrypted PDF: a password is required"
    pages: List[Dict[str, Any]] = []
    selected = reader.pages if not max_pages else reader.pages[:max_pages]
    for index, page in enumerate(selected):
        text = page.extract_text() or ""
        width = float(page.mediabox.width or 612)
        height = float(page.mediabox.height or 792)
        lines: List[Dict[str, Any]] = []
        for offset, raw in enumerate(text.splitlines()):
            _push_line(lines, raw, 0.0, float(offset * 12), width, float(offset * 12 + 11), 10.0, False)
        pages.append(_page_from_lines(index + 1, width, height, lines))
    return pages, {}, ""



def _read_minipdf(path: str, max_pages: int) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    """Standard-library fallback: only imported and called after the other backends fail."""
    from . import minipdf  # lazy: never imported at module level

    document = minipdf.parse_document(path, max_pages or None)
    if getattr(document, "encrypted", False):
        return [], {}, "encrypted PDF: a password is required"
    if getattr(document, "error", ""):
        return [], {}, str(document.error)
    pages: List[Dict[str, Any]] = []
    for page in document.pages:
        lines: List[Dict[str, Any]] = []
        rows: Dict[int, List[Any]] = {}
        for run in page.runs:
            if not (run.text or "").strip():
                continue
            rows.setdefault(int(round(run.y0)), []).append(run)
        for row in sorted(rows):
            runs = sorted(rows[row], key=lambda item: item.x0)
            text = ""
            previous = None
            for run in runs:
                if previous is not None:
                    gap = run.x0 - previous.x1
                    if gap > 0.18 * max(run.size or 10.0, previous.size or 10.0) and text and not text.endswith(" "):
                        text += " "
                text += run.text
                previous = run
            size = max((run.size or 10.0) for run in runs)
            bold = any(int(getattr(run, "flags", 0)) & 1 for run in runs)
            _push_line(lines, text, runs[0].x0, min(run.y0 for run in runs), runs[-1].x1,
                       max(run.y1 for run in runs), size, bold)
        pages.append(_page_from_lines(page.number, page.width, page.height, lines))
    if not any(page["lines"] for page in pages):
        return pages, {}, "no text layer on any page; no OCR text was invented"
    return pages, {k: v for k, v in (getattr(document, "metadata", {}) or {}).items() if v}, ""


BACKENDS = (
    ("pymupdf", _read_fitz),
    ("pdfplumber", _read_pdfplumber),
    ("pypdf", _read_pypdf),
    ("minipdf", _read_minipdf),
)


def _backend_version(name: str) -> str:
    if name == "minipdf":
        try:
            from . import minipdf

            return "minipdf " + str(getattr(minipdf, "VERSION", ""))
        except Exception:
            return "minipdf"
    return ""


def _read_pdf(path: str, backend: str, max_pages: int) -> Dict[str, Any]:
    attempts: List[Dict[str, Any]] = []
    chosen: Optional[str] = None
    pages: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {}
    error = ""
    for name, reader in BACKENDS:
        if backend != "auto" and name != backend:
            continue
        try:
            candidate_pages, candidate_info, candidate_error = reader(path, max_pages)
        except Exception as exc:
            attempts.append({"backend": name, "ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
            continue
        chars = sum(len(line["text"]) for page in candidate_pages for line in page["lines"])
        attempts.append({"backend": name, "ok": True, "chars": chars, "pages": len(candidate_pages)})
        if candidate_error:
            error = candidate_error
            continue
        if chars > 0:
            pages, info, chosen, error = candidate_pages, candidate_info, name, ""
            break
        if not pages:
            pages, info, chosen = candidate_pages, candidate_info, name
            error = "no text layer on any page; no OCR text was invented"
    if not chosen:
        detail = error or "; ".join("%s: %s" % (a["backend"], a.get("error", "empty")) for a in attempts)
        error = "no PDF backend available" + ("; " + detail if detail else "")
    return {"pages": pages, "backend": chosen or "", "backend_info": info, "attempts": attempts, "error": error}


def _body_size(pages: List[Dict[str, Any]]) -> float:
    weights: Dict[float, int] = {}
    for page in pages:
        for line in page["lines"]:
            key = round(line["size"], 1)
            weights[key] = weights.get(key, 0) + len(line["text"])
    if not weights:
        return 10.0
    return max(weights.items(), key=lambda item: item[1])[0]


def _column_split(lines: List[Dict[str, Any]], body: float) -> Tuple[Optional[float], Optional[float]]:
    usable = [line for line in lines if line["text"]]
    if len(usable) < 8:
        return None, None
    left = min(line["x0"] for line in usable)
    right = max(line["x1"] for line in usable)
    width = right - left
    if width <= 0:
        return None, None
    counts: Dict[int, int] = {}
    for line in usable:
        bucket = int(round(line["x0"] / 6.0)) * 6
        counts[bucket] = counts.get(bucket, 0) + 1
    starts = sorted(counts)
    best: Optional[Tuple[int, float, float]] = None
    for first in starts:
        for second in starts:
            if second - first < 0.25 * width:
                continue
            cut = (first + second) / 2.0
            left_count = sum(1 for line in usable if line["x0"] < cut - 0.03 * width)
            right_count = sum(1 for line in usable if line["x0"] > cut + 0.03 * width)
            if left_count >= 0.3 * len(usable) and right_count >= 0.3 * len(usable):
                score = counts[first] + counts[second]
                if best is None or score > best[0]:
                    best = (score, float(first), float(second))
    if best is None:
        return None, None
    return best[1], best[2]


def _ordered_lines(page: Dict[str, Any], body: float) -> List[Dict[str, Any]]:
    lines = [line for line in page["lines"] if line["text"]]
    lines = [line for line in lines if (line["y1"] - line["y0"]) <= 3.0 * max(line["size"], 1.0)]
    if not lines:
        return []
    left_start, right_start = _column_split(lines, body)
    if left_start is None or right_start is None:
        for line in lines:
            line["column"] = 0
        return sorted(lines, key=lambda line: (round(line["y0"], 1), line["x0"]))
    right_edge = max(line["x1"] for line in lines)
    for line in lines:
        if line["x1"] <= right_start - 2.0:
            line["column"] = 0
        elif line["x0"] >= right_start - 2.0:
            line["column"] = 1
        else:
            spans = line["x1"] > right_start + 0.3 * (right_edge - right_start)
            line["column"] = -1 if spans else 0
    ordered: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []

    def flush() -> None:
        while pending:
            pending.sort(key=lambda line: (line["column"], round(line["y0"], 1), line["x0"]))
            ordered.append(pending.pop(0))

    for line in sorted(lines, key=lambda line: (round(line["y0"], 1), line["x0"])):
        if line["column"] == -1:
            flush()
            ordered.append(line)
        else:
            pending.append(line)
    flush()
    return ordered


def _join_lines(parts: List[str]) -> str:
    out = ""
    for part in parts:
        part = norm_space(part)
        if not part:
            continue
        if not out:
            out = part
        elif out.endswith("-") and part[:1].islower() and "-" not in part[:2]:
            out = out[:-1] + part
        else:
            out = out + " " + part
    return norm_space(out)


def _merge_fragments(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ordered = list(lines)
    merged: List[Dict[str, Any]] = []
    for line in ordered:
        if merged:
            previous = merged[-1]
            same_line = abs(line["y0"] - previous["y0"]) < 0.6 * max(previous["size"], line["size"])
            gap = line["x0"] - previous["x1"]
            same_column = line.get("column", 0) == previous.get("column", 0)
            if same_line and same_column and gap < 2.5 * max(previous["size"], line["size"]):
                joiner = " " if gap > 0.2 * previous["size"] else ""
                previous["text"] = norm_space(previous["text"] + joiner + line["text"])
                previous["x1"] = max(previous["x1"], line["x1"])
                previous["y1"] = max(previous["y1"], line["y1"])
                previous["size"] = max(previous["size"], line["size"])
                previous["bold"] = previous["bold"] or line["bold"]
                continue
        merged.append(dict(line))
    return merged


def _front_matter(ordered: List[Dict[str, Any]], body: float) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    stop = None
    for line in ordered:
        low = norm_space(line["text"]).lower().rstrip(" .:")
        if low in ("abstract", "summary") or re.match(r"^1\.?\s*introduction$", low):
            stop = line["y0"]
            break
    top = [line for line in ordered if line["y1"] <= (stop if stop is not None else 0.5 * max(
        [line["y0"] for line in ordered], default=0.0))]
    if not top:
        return [], []
    title_size = max((line["size"] for line in top), default=0.0)
    if title_size <= body * 1.15:
        return [], []
    titles = [line for line in top if line["size"] >= title_size * 0.92]
    fronts = [line for line in top if title_size * 0.92 > line["size"] >= body * 0.88]
    return titles, fronts


def _is_heading_line(line: Dict[str, Any], body: float, base_x0: float, col_width: float) -> bool:
    text = norm_space(line["text"])
    if not text or len(text) > 160:
        return False
    words = text.split()
    if len(words) > 18:
        return False
    low = text.lower().rstrip(":")
    low = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", low)
    if low in KNOWN_TOP and len(words) <= 8:
        return True
    match = SECTION_NUM_RE.match(text)
    if match and len(words) <= 16 and line["size"] >= body * 0.95 and not text.endswith((".", ",", ";")):
        first = match.group(1).split(".")[0]
        if first.isdigit() and int(first) >= 1 and ":" not in text:
            return True
    if re.match(r"^(?:appendix|appendices)\b", text, re.I) and len(words) <= 12 and not text.endswith("."):
        return True
    flush = base_x0 <= 0 or line["x0"] <= base_x0 + 0.9 * body
    narrow = col_width <= 0 or (line["x1"] - line["x0"]) < 0.78 * col_width
    if text.isupper() and 1 <= len(words) <= 10 and flush and line["size"] >= body * 0.95 \
            and not re.search(r"\d\.\d", text):
        return True
    if line["size"] >= body * 1.14 and flush and len(words) <= 18 and not text.endswith((".", ",", ";", "-")):
        return True
    if line["bold"] and flush and narrow and line["size"] >= body * 0.95 and len(text) <= 70 \
            and len(words) <= 12 and not text.endswith((".", ",", ";", ":", "-")):
        return True
    return False


def _level_of(text: str, size: float, body: float) -> int:
    match = SECTION_NUM_RE.match(text)
    if match and match.group(1)[0].isdigit():
        return min(3, match.group(1).count(".") + 1)
    return 1


def _assemble(pages: List[Dict[str, Any]]) -> Dict[str, Any]:
    body = _body_size(pages)
    blocks: List[Dict[str, Any]] = []
    raw_sections: List[Dict[str, Any]] = []
    metadata: Dict[str, Any] = {"title": "", "authors": [], "abstract": "", "abstract_locator": "",
                                "identifiers": {}, "n_pages": len(pages), "body_size": body}
    first_page_text = norm_space(" ".join(line["text"] for line in (pages[0]["lines"] if pages else [])))
    arxiv = re.search(r"arXiv:\s*([0-9]{4}\.[0-9]{4,5})(v\d+)?", first_page_text)
    if arxiv:
        metadata["identifiers"]["arxiv"] = arxiv.group(1) + (arxiv.group(2) or "")
    doi = re.search(r"\b(10\.\d{4,9}/\S+)", first_page_text)
    if doi:
        metadata["identifiers"]["doi"] = doi.group(1).rstrip(".,;)")

    title_parts: List[str] = []
    author_lines: List[str] = []
    current: Optional[Dict[str, Any]] = None
    for page_index, page in enumerate(pages):
        ordered = _merge_fragments(_ordered_lines(page, body))
        if not ordered:
            continue
        page_height = page.get("height") or 792.0
        kept: List[Dict[str, Any]] = []
        for line in ordered:
            if line["size"] < body * 0.9:
                continue
            if line["y1"] < 0.05 * page_height or line["y0"] > 0.95 * page_height:
                continue
            kept.append(line)
        ordered = kept
        usable = [line for line in ordered if len(line["text"]) > 8]
        base_x0 = min((line["x0"] for line in usable), default=0.0)
        col_width = max((line["x1"] - line["x0"] for line in usable), default=0.0)
        titles, fronts = _front_matter(ordered, body) if page_index == 0 else ([], [])
        title_ids = {id(line) for line in titles}
        front_ids = {id(line) for line in fronts}
        for line in titles:
            if not line["text"].endswith((".", "!", "?")):
                title_parts.append(line["text"])
        for line in fronts:
            if not AFFILIATION_RE.search(line["text"]) and len(line["text"]) < 160:
                author_lines.append(line["text"])
        block_lines: List[Dict[str, Any]] = []
        previous: Optional[Dict[str, Any]] = None

        def flush_block() -> None:
            nonlocal block_lines
            if not block_lines:
                return
            text = _join_lines([item["text"] for item in block_lines])
            bbox = [round(min(item["x0"] for item in block_lines), 2), round(min(item["y0"] for item in block_lines), 2),
                    round(max(item["x1"] for item in block_lines), 2), round(max(item["y1"] for item in block_lines), 2)]
            column = block_lines[0].get("column", 0)
            block_lines = []
            if not text:
                return
            block_id = len([b for b in blocks if b["page"] == page["number"]]) + 1
            block = {"locator": "p%d:b%d" % (page["number"], block_id), "page": page["number"],
                     "block": block_id, "kind": "paragraph", "text": text, "bbox": bbox,
                     "column": column, "size": body}
            blocks.append(block)
            if current is not None:
                current["paragraphs"].append({"text": text, "locator": block["locator"], "page": page["number"]})

        for line in ordered:
            if id(line) in title_ids or id(line) in front_ids:
                continue
            text = line["text"]
            if re.match(r"^(?:Figure|Fig\.|Table|Tab\.)\s*\d+", text, re.I):
                flush_block()
                continue
            if _is_heading_line(line, body, base_x0, col_width):
                flush_block()
                block_id = len([b for b in blocks if b["page"] == page["number"]]) + 1
                locator = "p%d:b%d" % (page["number"], block_id)
                blocks.append({"locator": locator, "page": page["number"], "block": block_id,
                               "kind": "heading", "text": text, "bbox": [0, 0, 0, 0],
                               "column": line.get("column", 0), "size": line["size"]})
                number = SECTION_NUM_RE.match(text).group(1) if SECTION_NUM_RE.match(text) else ""
                title = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", text).strip() or text
                current = {"heading": text, "title": title, "number": number,
                           "level": _level_of(text, line["size"], body),
                           "locator": locator, "parent": "", "paragraphs": []}
                raw_sections.append(current)
                previous = line
                continue
            if previous is not None:
                same_column = previous.get("column", 0) == line.get("column", 0)
                gap = line["y0"] - previous["y1"]
                if not same_column or gap > 1.7 * body:
                    flush_block()
                elif previous["text"].rstrip().endswith((".", "!", "?", "。", "！", "？")) \
                        and line["x0"] > previous["x0"] + 1.6 * body:
                    flush_block()
            block_lines.append(line)
            previous = line
        flush_block()

    if title_parts:
        metadata["title"] = _join_lines(title_parts)
    if author_lines:
        joined = " ".join(author_lines)
        metadata["authors"] = [part.strip() for part in re.split(r",|\band\b|;", joined) if part.strip()][:12]
    for section in raw_sections:
        if norm_space(section["title"]).lower() in ("abstract", "summary", "摘要"):
            metadata["abstract"] = " ".join(part["text"] for part in section["paragraphs"])
            metadata["abstract_locator"] = (section["paragraphs"][0]["locator"] if section["paragraphs"]
                                            else section["locator"])
            break
    return {"blocks": blocks, "sections": raw_sections, "metadata": metadata, "warnings": []}


def _looks_like_text_heading(line: str) -> Tuple[bool, str, int]:
    text = norm_space(line)
    if not text or len(text) > 96:
        return False, "", 0
    if text.endswith((".", ",", ";", ":", "。", "，", "；", "：")):
        return False, "", 0
    match = SECTION_NUM_RE.match(text)
    if match and len(match.group(2).split()) <= 12:
        number = match.group(1)
        level = number.count(".") + 1 if re.match(r"^[0-9]", number) else 1
        return True, number, level
    low = text.lower().strip()
    if low in KNOWN_TOP and len(text.split()) <= 8:
        return True, "", 1
    if text.isupper() and 1 <= len(text.split()) <= 8 and len(text) <= 70:
        return True, "", 1
    if re.match(r"^(?:abstract|摘要)", low):
        return True, "", 1
    return False, "", 0


def _payload_from_text(text: str, path: str) -> Dict[str, Any]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    pages = text.split("\f")
    blocks: List[Dict[str, Any]] = []
    raw_sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for page_no, page_text in enumerate(pages, start=1):
        paragraphs: List[str] = []
        for chunk in re.split(r"\n\s*\n", page_text):
            buffer: List[str] = []
            for line in (line.strip() for line in chunk.splitlines()):
                if not line:
                    continue
                is_heading, _number, _level = _looks_like_text_heading(line)
                if is_heading:
                    if buffer:
                        paragraphs.append(_join_text_lines(buffer))
                        buffer = []
                    paragraphs.append(line)
                else:
                    buffer.append(line)
            if buffer:
                paragraphs.append(_join_text_lines(buffer))
        block_no = 0
        for paragraph in paragraphs:
            if not paragraph:
                continue
            block_no += 1
            locator = "p%d:b%d" % (page_no, block_no)
            is_heading, number, level = _looks_like_text_heading(paragraph)
            blocks.append({"locator": locator, "page": page_no, "block": block_no,
                           "kind": "heading" if is_heading else "paragraph",
                           "text": paragraph, "bbox": [0, 0, 0, 0], "column": 0, "size": 10.0})
            if is_heading:
                number, title = (SECTION_NUM_RE.match(paragraph).group(1), SECTION_NUM_RE.match(paragraph).group(2)) \
                    if SECTION_NUM_RE.match(paragraph) else ("", paragraph)
                current = {"heading": paragraph, "title": norm_space(title), "number": number,
                           "level": level, "locator": locator, "parent": "", "paragraphs": []}
                raw_sections.append(current)
            elif current is not None:
                current["paragraphs"].append({"text": paragraph, "locator": locator, "page": page_no})
    first_lines = [line.strip() for line in re.split(r"\n\s*\n", text)[0].splitlines() if line.strip()]
    title = ""
    if first_lines:
        guess = first_lines[0]
        if 10 <= len(guess) <= 300 and not guess.endswith((".", "。", "！", "？", "!", "?")):
            title = guess
    if not title:
        title = os.path.splitext(os.path.basename(path))[0].replace("_", " ").replace("-", " ").strip()
    abstract, abstract_locator = "", ""
    for section in raw_sections:
        if norm_space(section["title"]).lower() in ("abstract", "summary", "摘要"):
            abstract = " ".join(p["text"] for p in section["paragraphs"])
            abstract_locator = section["paragraphs"][0]["locator"] if section["paragraphs"] else section["locator"]
            break
    metadata = {"title": title, "authors": [], "abstract": abstract, "abstract_locator": abstract_locator,
                "identifiers": {}, "n_pages": len(pages), "body_size": 10.0}
    return {"blocks": blocks, "sections": raw_sections, "metadata": metadata, "warnings": []}


def _join_text_lines(lines: List[str]) -> str:
    out = ""
    for line in lines:
        line = norm_space(line)
        if not line:
            continue
        if not out:
            out = line
        elif CJK_RE.search(out[-1]) and CJK_RE.search(line[0]):
            out += line
        else:
            out += " " + line
    return norm_space(out)


def _decode(raw: bytes) -> Tuple[str, str]:
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except Exception:
            continue
    return raw.decode("utf-8", "replace"), "utf-8-replace"


def _text_from_file(path: str) -> Tuple[str, str]:
    with open(path, "rb") as handle:
        raw = handle.read()
    return _decode(raw)


def load_material(path: str, backend: str = "auto", max_pages: int = 0) -> Dict[str, Any]:
    result: Dict[str, Any] = {"ok": False, "error": "", "kind": "", "info": {}, "payload": None}
    if not os.path.isfile(path):
        result["error"] = "material not found: %s" % os.path.basename(path)
        return result
    suffix = os.path.splitext(path)[1].lower()
    with open(path, "rb") as handle:
        head = handle.read(8)
    kind = "pdf" if suffix == ".pdf" or head.startswith(b"%PDF") else "text"
    result["kind"] = kind
    if kind == "pdf":
        pdf = _read_pdf(path, backend, max_pages)
        info = {
            "path": os.path.basename(path), "kind": "pdf", "sha256": sha256_file(path),
            "size_bytes": os.path.getsize(path),
            "pages": len(pdf["pages"]), "backend": pdf["backend"],
            "backend_version": _backend_version(pdf["backend"]), "chars": sum(len(line["text"]) for page in pdf["pages"] for line in page["lines"]),
            "probe": {"attempts": pdf["attempts"]}, "pdf_info": pdf["backend_info"],
        }
        result["info"] = info
        if pdf["error"] and not pdf["pages"]:
            result["error"] = pdf["error"]
            return result
        if not any(page["lines"] for page in pdf["pages"]):
            result["error"] = pdf["error"] or "no text layer on any page; no OCR text was invented"
            return result
        payload = _assemble(pdf["pages"])
        payload["metadata"]["pdf_info"] = pdf["backend_info"]
        payload["warnings"] = [pdf["error"]] if pdf["error"] else []
        result.update({"ok": True, "payload": payload, "info": info})
        return result
    text, encoding = _text_from_file(path)
    if not text.strip():
        result["error"] = "text material is empty after decoding"
        return result
    payload = _payload_from_text(text, path)
    result["info"] = {
        "path": os.path.basename(path), "kind": "text", "sha256": sha256_file(path),
        "size_bytes": os.path.getsize(path), "pages": payload["metadata"]["n_pages"],
        "backend": "text-file", "backend_version": "stdlib", "chars": len(text),
        "probe": {"attempts": []}, "encoding": encoding,
    }
    result.update({"ok": True, "payload": payload})
    return result
