# -*- coding: utf-8 -*-
"""tldoc — material file -> ordered paragraph blocks with page:block locators.

PDF handling is delegated to the vendored pure-Python engine `pdfkit` (it owns
layout analysis, reading order, hyphenation and text-layer detection).  This
module only adds what the translation task needs: roles, section carry-down,
cross-page continuation merging and a stable order.

A block is addressed as `p<page>:b<block>` inside its document; the document
index is kept in its own field so the locator stays the same shape the other
challenge skills use.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:  # vendored engine, always shipped next to this file
    from pdfkit import backends, layout, structure, tables
    _HAS_PDFKIT = True
    _PK_ERROR = ""
except Exception as exc:  # noqa: BLE001
    _HAS_PDFKIT = False
    _PK_ERROR = f"{type(exc).__name__}: {exc}"

TRANSLATE_KINDS = {"title", "heading", "paragraph", "caption", "table", "equation", "footnote"}
SKIP_REASON = {
    "front": "author / affiliation front matter (not translation content)",
    "footer": "running footer or page number",
    "header": "running header",
    "rotated": "rotated figure or axis text (image-side content)",
    "reference": "bibliography entry (bibliographic data, kept as-is)",
    "toc": "table of contents",
    "page_number": "page number",
}
TABLE_LIKE = re.compile(r"^\s*\|.*\|\s*$", re.M)

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
SENT_END = re.compile(r"[.!?。！？；;:：][\"'”’)\]]?\s*$")
LOWER_START = re.compile(r"^[a-z(,;:)\]–—-]")


@dataclass
class Block:
    bid: str
    doc: int
    page: int
    block: int
    locator: str
    order: int
    kind: str
    section: str
    level: int
    text: str
    role: str = "translate"
    skip_reason: str = ""
    parts: List[str] = field(default_factory=list)     # locators merged into this block
    page_end: int = 0
    column: int = -1
    protected: str = ""
    tokens: Dict[str, str] = field(default_factory=dict)
    queue: int = 0
    section_number: str = ""

    @property
    def chars(self) -> int:
        return len(self.text)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "bid": self.bid, "doc": self.doc, "page": self.page, "block": self.block,
            "locator": self.locator, "page_end": self.page_end or self.page,
            "order": self.order, "queue": self.queue, "kind": self.kind,
            "section": self.section, "section_number": self.section_number,
            "level": self.level, "chars": self.chars,
            "role": self.role, "skip_reason": self.skip_reason,
            "merged_from": self.parts if len(self.parts) > 1 else [],
            "column": self.column,
            "text": self.text, "protected": self.protected,
            "tokens": self.tokens,
        }


@dataclass
class DocResult:
    blocks: List[Block] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    status: str = "ok"          # ok | textless | encrypted | failed | partial

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "meta": self.meta,
                "n_blocks": len(self.blocks), "warnings": self.warnings}


# --------------------------------------------------------------------------- #
# text normalisation
# --------------------------------------------------------------------------- #

def clean_text(text: str, kind: str = "paragraph") -> str:
    """Whitespace normalisation that never rewrites wording."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00ad", "")            # soft hyphen
    text = re.sub(r"(?<=[A-Za-z])-\n(?=[a-z])", "", text)   # de-hyphenate across lines
    if kind in {"table", "equation"}:
        lines = [re.sub(r"[ \t]+", " ", ln).rstrip() for ln in text.split("\n")]
        return "\n".join(ln for ln in lines if ln.strip()).strip()
    text = re.sub(r"\s*\n\s*", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #

def extract_pdf(path: str, doc_index: int = 1, max_pages: Optional[int] = None) -> DocResult:
    result = DocResult()
    if not _HAS_PDFKIT:
        result.status = "failed"
        result.warnings.append(f"vendored pdf engine unavailable: {_PK_ERROR}")
        return result
    if not os.path.isfile(path):
        result.status = "failed"
        result.warnings.append(f"material file missing: {path}")
        return result

    doc = backends.open_document(path, max_pages=max_pages)
    if getattr(doc, "error", ""):
        result.status = "encrypted" if "encrypt" in str(doc.error).lower() else "failed"
        result.warnings.append(f"PDF could not be read: {doc.error}")
        result.meta = {"file": os.path.basename(path), "backend": "", "pages": 0,
                       "read_error": str(doc.error)}
        return result

    info = layout.analyze(doc)
    try:
        tbls, _tstats = tables.detect(doc, float(info.get("body_size") or 10.0))
    except Exception as exc:  # noqa: BLE001  (table detection is optional)
        tbls = []
        result.warnings.append(f"table detection skipped: {type(exc).__name__}: {exc}")
    built = structure.build(doc, info, tbls)
    stats = built.get("stats") or {}
    result.meta = {
        "file": os.path.basename(path),
        "pages": stats.get("n_pages", len(getattr(doc, "pages", []) or [])),
        "backend": stats.get("backend") or getattr(doc, "backend", ""),
        "backend_version": stats.get("backend_version", ""),
        "characters": stats.get("characters", 0),
        "textless_pages": stats.get("textless_pages") or [],
        "n_tables": stats.get("n_tables", 0),
        "n_figures": stats.get("n_figures", 0),
        "n_equations": stats.get("n_equations", 0),
        "n_references": stats.get("n_references", 0),
        "metadata": built.get("metadata") or {},
    }
    textless = result.meta["textless_pages"]
    if stats.get("characters", 0) < 40:
        result.status = "textless"
        result.warnings.append(
            "PDF has no usable text layer (%d pages, %s chars): needs OCR; "
            "no translation is fabricated from images" % (result.meta["pages"], stats.get("characters", 0))
        )
        return result
    if textless:
        result.warnings.append(
            "pages without a text layer: %s (marked in scope.excluded, not translated)" % textless
        )
        result.status = "partial"

    sections = built.get("sections") or []
    for raw in built.get("blocks") or []:
        kind = str(raw.get("kind") or "paragraph")
        text = clean_text(raw.get("text") or "", kind)
        if not text:
            continue
        block = Block(
            bid="", doc=doc_index, page=int(raw.get("page") or 1), block=int(raw.get("block") or 0),
            locator=str(raw.get("locator") or ""), order=0, kind=kind,
            section=str(raw.get("section") or ""), level=int(raw.get("level") or 0),
            text=text, column=int(raw.get("column") if raw.get("column") is not None else -1),
            page_end=int(raw.get("page") or 1),
        )
        if not block.locator:
            block.locator = f"p{block.page}:b{block.block}"
        block.role = "translate" if kind in TRANSLATE_KINDS else "skip"
        if block.role == "skip":
            block.skip_reason = SKIP_REASON.get(kind, f"non-prose block kind '{kind}'")
        if block.page in textless:
            block.role = "skip"
            block.skip_reason = "page has no text layer; content not extracted"
        result.blocks.append(block)

    result.meta["sections"] = [
        {"number": s.get("number", ""), "title": s.get("title", ""),
         "level": s.get("level", 1), "locator": s.get("locator", "")}
        for s in sections
    ]
    return result


# --------------------------------------------------------------------------- #
# plain text
# --------------------------------------------------------------------------- #

def split_text_paragraphs(text: str) -> List[Tuple[str, str]]:
    """Return [(kind, text)] for a plain-text material.

    Blank lines separate paragraphs, `|` rows become one table block (line breaks
    preserved), short numbered lines and well-known section names become headings,
    and everything after a References/Bibliography heading is marked as bibliography.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    SECTION_NAMES = {"abstract", "introduction", "background", "related work", "method",
                     "methods", "approach", "experiments", "evaluation", "results",
                     "discussion", "conclusion", "conclusions", "limitations",
                     "acknowledgements", "acknowledgments", "appendix", "references",
                     "bibliography", "参考文献"}

    lines = text.split("\n")
    blocks: List[Tuple[str, str]] = []
    buffer: List[str] = []

    def flush() -> None:
        if not buffer:
            return
        joined = " ".join(ln.strip() for ln in buffer if ln.strip())
        if joined:
            blocks.append(("paragraph", joined))
        buffer.clear()

    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        if not line:
            flush()
            i += 1
            continue
        if line.startswith("|"):                      # markdown-ish table run
            flush()
            rows: List[str] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            blocks.append(("table", "\n".join(rows)))
            continue
        if re.match(r"^#{1,6}\s+\S", line):           # explicit markdown heading
            flush()
            blocks.append(("heading", re.sub(r"^#{1,6}\s+", "", line)))
            i += 1
            continue
        if re.match(r"^(Figure|Fig\.|Table|图|表)\s*\d", line, re.I):
            flush()
            caption = [line]
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith("|"):
                caption.append(lines[i].strip())
                i += 1
            blocks.append(("caption", " ".join(caption)))
            continue
        buffer.append(line)
        i += 1
    flush()

    # second pass: promote short stand-alone lines to headings, mark references
    final: List[Tuple[str, str]] = []
    in_references = False
    for index, (kind, body) in enumerate(blocks):
        if kind != "paragraph":
            final.append((kind, body))
            continue
        low = body.strip().strip(".").lower()
        numbered = re.match(r"^\d+(?:\.\d+)*\s+\S", body.strip()) and len(body) < 90
        named = low in SECTION_NAMES and len(body) < 40
        next_block = blocks[index + 1] if index + 1 < len(blocks) else None
        next_is_abstract = bool(next_block) and next_block[1].strip().lower() in {"abstract", "摘要"}
        if in_references:
            final.append(("reference", body))
            continue
        if numbered or named:
            final.append(("heading", body))
            if low in {"references", "bibliography", "参考文献"}:
                in_references = True
            continue
        if next_is_abstract and len(body) < 160 and not re.search(r"[.!?。！？]\s*$", body):
            final.append(("title", body))
            continue
        if index == 0 and len(body) < 120 and not re.search(r"[.!?。！？]\s*$", body):
            final.append(("title", body))
            continue
        final.append((kind, body))
    return final


def _text_block(kind: str, text: str, doc_index: int, index: int) -> Block:
    cleaned = clean_text(text, kind)
    block = Block(bid="", doc=doc_index, page=1, block=index, locator=f"p1:b{index}", order=0,
                  kind=kind, section="", level=0, text=cleaned, page_end=1, column=0)
    block.role = "translate" if kind in TRANSLATE_KINDS else "skip"
    if block.role == "skip":
        block.skip_reason = SKIP_REASON.get(kind, f"non-prose block kind '{kind}'")
    return block


def extract_text_file(path: str, doc_index: int = 1) -> DocResult:
    result = DocResult()
    raw = _read_text(path)
    if raw is None:
        result.status = "failed"
        result.warnings.append(f"material file unreadable: {path}")
        return result
    paragraphs = split_text_paragraphs(raw)
    if not paragraphs:
        result.status = "failed"
        result.warnings.append("material text is empty")
        return result
    for i, (kind, text) in enumerate(paragraphs, start=1):
        block = _text_block(kind, text, doc_index, i)
        if block.text:
            result.blocks.append(block)
    result.meta = {"file": os.path.basename(path), "pages": 1, "backend": "text",
                   "characters": len(raw), "textless_pages": [],
                   "locator_scheme": "text paragraph index (p1:b<index>)"}
    return result


def _read_text(path: str) -> Optional[str]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, LookupError):
            continue
        except OSError:
            return None
    return None


# --------------------------------------------------------------------------- #
# continuation merging
# --------------------------------------------------------------------------- #

def merge_continuations(blocks: List[Block]) -> List[Block]:
    """Join a paragraph that continues on the next page/column.

    Conservative by design: same section, both paragraphs, previous one does not
    end a sentence, next one starts like a continuation, and the pair crosses a
    page or column boundary.  Every merge is recorded in `parts` so the reader can
    still walk back to both original blocks.
    """
    out: List[Block] = []
    for block in blocks:
        if out and _should_merge(out[-1], block):
            prev = out[-1]
            joiner = "" if prev.text.endswith("-") else " "
            prev.text = clean_text(prev.text.rstrip(" -") + joiner + block.text, "paragraph")
            prev.parts.append(block.locator)
            prev.page_end = max(prev.page_end, block.page_end)
            continue
        out.append(block)
    return out


def _should_merge(prev: Block, cur: Block) -> bool:
    if prev.role != "translate" or cur.role != "translate":
        return False
    if prev.kind not in {"paragraph", "caption"} or cur.kind != "paragraph":
        return False
    if prev.section != cur.section:
        return False
    boundary = cur.page > prev.page_end or (cur.page == prev.page and cur.column > prev.column and prev.column >= 0)
    if not boundary:
        return False
    if SENT_END.search(prev.text) or prev.text.endswith("-"):
        return False
    return bool(LOWER_START.match(cur.text)) or cur.text[:1].islower()


def finalize_order(blocks: List[Block], doc_index: int) -> List[Block]:
    """Assign order/bid/queue and drop blocks that carry no translatable text."""
    ordered = [b for b in blocks if b.text.strip()]
    current = ""
    for i, block in enumerate(ordered):
        block.order = i + 1
        if block.doc > 1:
            block.bid = f"d{block.doc}:{block.locator}"
        else:
            block.bid = block.locator
        if block.kind == "heading":
            match = re.match(r"^\s*(\d+(?:\.\d+)*)\b", block.text)
            current = match.group(1) if match else ""
        block.section_number = current
    return ordered


def priority_tier(block: Block, first_section: str = "") -> int:
    kind, section = block.kind, (block.section or "")
    if kind in {"title", "heading"}:
        return 0
    if kind == "caption" or section.lower().startswith("abstract") or section == first_section:
        return 1
    if kind in {"table", "equation", "footnote"}:
        return 3
    return 2


def assign_queue(blocks: List[Block], prioritized: bool) -> List[Block]:
    first_section = next((b.section for b in blocks if b.kind == "heading" and b.role == "translate"), "")
    if not prioritized:
        for i, block in enumerate(blocks):
            block.queue = i
        return blocks
    indexed = [(priority_tier(b, first_section), b.order, i, b) for i, b in enumerate(blocks)]
    indexed.sort(key=lambda t: (t[0], t[1]))
    for q, (_tier, _order, _i, block) in enumerate(indexed):
        block.queue = q
    return blocks


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #

def read_material(material, doc_index: int = 1, max_pages: Optional[int] = None) -> DocResult:
    if material.kind == "pdf":
        return extract_pdf(material.path, doc_index=doc_index, max_pages=max_pages)
    if material.kind == "text" and material.text is not None:
        tmp = DocResult()
        paragraphs = split_text_paragraphs(material.text)
        for i, (kind, text) in enumerate(paragraphs, start=1):
            block = _text_block(kind, text, doc_index, i)
            if block.text:
                tmp.blocks.append(block)
        tmp.meta = {"file": material.label, "pages": 1, "backend": "inline-text",
                    "characters": len(material.text), "textless_pages": []}
        return tmp
    if material.kind == "text" and material.path:
        return extract_text_file(material.path, doc_index=doc_index)
    failed = DocResult(status="failed")
    failed.warnings.append(material.note or f"material kind {material.kind!r} is not supported by the text pipeline")
    failed.meta = {"file": material.label, "pages": 0}
    return failed


def digest_blocks(blocks: List[Block]) -> str:
    h = hashlib.sha256()
    for block in blocks:
        h.update((block.bid + "\x1f" + block.text + "\x1e").encode("utf-8"))
    return h.hexdigest()
