# -*- coding: utf-8 -*-
"""Structure recovery: locatable blocks, sections, metadata, figures, references.

Everything here is heuristic but *evidence preserving*: every block keeps the
source lines and a `p<page>:b<block>` locator; text is copied verbatim from the
PDF text layer (only line-break dehyphenation is applied, and it is recorded in
`stats.dehyphenated_lines`).  When a structure cannot be recovered the block is
kept with an explicit uncertainty instead of being dropped or invented.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import layout as layout_mod
from . import util
from .model import Block, Document, Equation, Figure, Line, Page, Table

CAPTION_FIG_RE = re.compile(r"^\s*(Figure|Fig\.|FIGURE|Fig)\s*([0-9]+[a-zA-Z]?|[IVX]+)\s*[.:|]\s*(.*)$")
CAPTION_TAB_RE = re.compile(r"^\s*(Table|Tab\.|TABLE)\s*([0-9]+[a-zA-Z]?|[IVX]+)\s*[.:|]\s*(.*)$")
SECTION_NUM_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(\S.*)$")
APPENDIX_RE = re.compile(r"^\s*([A-Z])(?:\.\d{1,2})*\.?\s+([A-Z][a-z]|[A-Z][A-Z]|Appendix|Additional)")
EQ_NUM_RE = re.compile(r"[\(\[\{]\s*(\d{1,3}[a-z]?|[A-Z]\d{1,2})\s*[\)\]\}]\s*$")
EQ_NUM_ONLY_RE = re.compile(r"^[\(\[\{]\s*\d{1,3}[a-z]?\s*[\)\]\}]$")
BULLET_RE = re.compile(r"^\s*(?:[•·▪◦‣●○◆◇\-–—\u2022]|\(?\d{1,2}[.)]|[a-zA-Z][.)])\s+")
REF_MARK_RE = re.compile(r"^\s*(?:\[\d{1,3}\]|\(\d{1,3}\)|\d{1,3}\.)\s+")
MATH_FONT_KEYS = ("cmmi", "cmsy", "cmex", "cmbx", "msam", "msbm", "stix", "math", "symbol", "euclid", "lmmi")
MISSING_GLYPH_CHARS = "\ufffd\uf0e0\uf0b7\uf020"

KNOWN_TOP = {
    "abstract": 1, "introduction": 1, "related work": 1, "background": 1,
    "preliminaries": 1, "method": 1, "methods": 1, "approach": 1,
    "experiments": 1, "experiment": 1, "evaluation": 1, "results": 1,
    "result": 1, "analysis": 1, "discussion": 1, "conclusion": 1,
    "conclusions": 1, "references": 1, "bibliography": 1, "appendix": 1,
    "acknowledgments": 1, "acknowledgements": 1, "limitations": 1,
    "future work": 1, "supplementary material": 1, "author contributions": 1,
}
REFERENCE_HEADINGS = {"references", "bibliography", "works cited", "literature cited"}
APPENDIX_HEADINGS = {"appendix", "appendices", "acknowledgments", "acknowledgements",
                     "author contributions", "supplementary material"}


# --------------------------------------------------------------------------- #
# public entry
# --------------------------------------------------------------------------- #


def build(doc: Document, info: Dict[str, Any], tables: List[Table]) -> Dict[str, Any]:
    body = float(info.get("body_size") or 10.0)
    _mark_table_lines(doc, tables)
    _classify_lines(doc, body)
    builder = _Builder(doc, body, tables)
    builder.run()
    payload = builder.serialize()
    payload["metadata"] = _metadata(doc, payload, body)
    figs, extra_tables = _figures(doc, payload["blocks"], tables)
    payload["figures"] = [f.to_dict() for f in figs]
    payload["tables"] = _tables(tables, extra_tables)
    payload["references"] = _references(payload["blocks"])
    payload["equations"] = _equations(payload["blocks"])
    payload["footnotes"] = _footnotes(payload["blocks"])
    payload["headers_footers"] = _headers_footers(payload["blocks"])
    payload["stats"].update(_stats(doc, payload))
    payload["warnings"].extend(_warnings(doc, info))
    return payload


# --------------------------------------------------------------------------- #
# pre-pass: table lines, line classes
# --------------------------------------------------------------------------- #


def _mark_table_lines(doc: Document, tables: List[Table]) -> None:
    for page in doc.pages:
        page.layouts.setdefault("table_seq", {})
    by_page: Dict[int, List[Table]] = {}
    for t in tables:
        by_page.setdefault(t.page, []).append(t)
    for page_no, items in by_page.items():
        page = doc.pages[page_no - 1]
        for ti, t in enumerate(items):
            x0, y0, x1, y1 = t.bbox
            for ln in page.lines:
                cx = (ln.x0 + ln.x1) / 2.0
                cy = (ln.y0 + ln.y1) / 2.0
                if x0 - 2 <= cx <= x1 + 2 and y0 - 3 <= cy <= y1 + 3:
                    if CAPTION_TAB_RE.match(ln.text) or CAPTION_FIG_RE.match(ln.text):
                        continue
                    if ln.kind in ("header", "footer", "rotated", "footnote"):
                        continue
                    ln.kind = "table"
                    page.layouts["table_seq"][ln.seq] = ti


def _classify_lines(doc: Document, body: float) -> None:
    for pi, page in enumerate(doc.pages):
        ordered = layout_mod.ordered_lines(page)
        bases = _column_bases(page, body)
        widths: Dict[int, float] = {}
        for col in {ln.column for ln in page.lines}:
            ws = [ln.width for ln in page.lines if ln.column == col and ln.text.strip()]
            widths[col] = util.quantile(ws, 0.8, 0.0)
        if pi == 0:
            _mark_front_matter(page, ordered, body)
        for ln in ordered:
            if ln.kind != "body":
                continue
            text = util.norm_space(ln.text)
            if not text:
                ln.kind = "empty"
                continue
            if CAPTION_FIG_RE.match(text) or CAPTION_TAB_RE.match(text):
                ln.kind = "caption"
                continue
            base = bases.get(ln.column, 0.0)
            width = widths.get(ln.column, 0.0)
            centered = width > 0 and abs(ln.xc - (base + width / 2.0)) < 0.10 * width
            indented = ln.x0 > base + 1.2 * ln.size
            if _is_equation(line=ln, body=body, centered=centered, indented=indented):
                ln.kind = "equation"
                continue
            if _is_heading(ln, body, base, width):
                ln.kind = "heading"
                continue
        _mark_equation_fragments(ordered, body)
    _mark_reference_region(doc, body)


def _mark_front_matter(page: Page, ordered: List[Line], body: float) -> None:
    abstract_y = None
    for ln in ordered:
        low = util.norm_space(ln.text).lower().rstrip(" .:")
        if low in ("abstract", "summary") or re.match(r"^1\.?\s*introduction$", low):
            abstract_y = ln.y0
            break
    top = [ln for ln in ordered if ln.y1 <= (abstract_y if abstract_y is not None else 0.5 * page.height)]
    if not top:
        return
    title_size = max((ln.size for ln in top if ln.text.strip()), default=0.0)
    if title_size <= body * 1.15:
        return
    for ln in top:
        if ln.kind != "body":
            continue
        if ln.size >= title_size * 0.92:
            ln.kind = "title"
        elif ln.size >= body * 0.88:
            ln.kind = "front"


def _is_heading(line: Line, body: float, base_x0: float = 0.0, col_width: float = 0.0) -> bool:
    text = util.norm_space(line.text)
    if not text or len(text) > 160:
        return False
    words = text.split()
    if len(words) > 18:
        return False
    low = text.lower().rstrip(":")
    low = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", low)
    if low in KNOWN_TOP and len(words) <= 8:
        return True
    m = SECTION_NUM_RE.match(text)
    if m and len(words) <= 16 and line.size >= body * 0.95 and not text.endswith((".", ",", ";")):
        first = m.group(1).split(".")[0]
        if first.isdigit() and int(first) >= 1 and ":" not in text:
            return True
    if APPENDIX_RE.match(text) and len(words) <= 12 and not text.endswith("."):
        return True
    flush = base_x0 <= 0 or line.x0 <= base_x0 + 0.9 * body
    narrow = col_width <= 0 or line.width < 0.78 * col_width
    if text.isupper() and 1 <= len(words) <= 10 and flush and line.size >= body * 0.95 and not re.search(r"\d\.\d", text):
        return True
    if line.size >= body * 1.14 and flush and len(words) <= 18 and not text.endswith((".", ",", ";", "-")):
        return True
    if (line.bold and flush and narrow and line.size >= body * 0.95 and len(text) <= 70
            and len(words) <= 12 and not text.endswith((".", ",", ";", ":", "-"))):
        return True
    return False


def _is_equation(line: Line, body: float, centered: bool = False, indented: bool = False) -> bool:
    """Display-equation detection from font class + placement, never meaning."""
    text = util.norm_space(line.text)
    if not text or len(text) > 220:
        return False
    if CAPTION_FIG_RE.match(text) or CAPTION_TAB_RE.match(text):
        return False
    total = max(1, len(text))
    math_chars = sum(len(r.text) for r in line.runs
                     if any(k in (r.font or "").lower() for k in MATH_FONT_KEYS))
    math_ratio = math_chars / float(total)
    numbered = bool(EQ_NUM_RE.search(text))
    symbols = util.has_math(text)
    words = text.split()
    display = centered or indented or numbered
    if numbered and (math_ratio > 0.25 or "=" in text or symbols):
        return True
    if display and "=" in text and math_ratio > 0.20 and len(words) <= 14 and not text.endswith("."):
        return True
    if display and math_ratio > 0.55 and len(words) <= 14 and (symbols or "=" in text):
        return True
    if display and symbols and len(words) <= 6 and len(text) <= 70 and re.search(r"[=<>≤≥≈∑∫]", text):
        return True
    return False


def _mark_equation_fragments(lines: List[Line], body: float) -> None:
    """The number '(1)' and a denominator '√dk' of a display equation are often
    separate lines from the main equation; attach them so the equation is not
    split or leaked into body prose."""
    for i, ln in enumerate(lines):
        if ln.kind != "body":
            continue
        text = util.norm_space(ln.text)
        if not text or len(text) > 50:
            continue
        if EQ_NUM_ONLY_RE.match(text):
            near = _nearest_equation(lines, i, max_gap=1.4 * max(6.0, ln.size))
            if near is not None:
                ln.kind = "equation"
            continue
        if i == 0 or len(text.split()) > 5:
            continue
        total = max(1, len(text))
        math_chars = sum(len(r.text) for r in ln.runs
                         if any(k in (r.font or "").lower() for k in MATH_FONT_KEYS))
        if math_chars / float(total) > 0.45 and lines[i - 1].kind == "equation":
            gap = ln.y0 - lines[i - 1].y1
            if gap <= 1.2 * max(6.0, ln.size):
                ln.kind = "equation"


def _nearest_equation(lines: List[Line], i: int, max_gap: float) -> Optional[Line]:
    for j in (i - 1, i + 1):
        if 0 <= j < len(lines) and lines[j].kind == "equation":
            gap = abs(lines[i].y0 - lines[j].y0)
            if gap <= max_gap:
                return lines[j]
    return None


def _mark_reference_region(doc: Document, body: float) -> None:
    in_refs = False
    for page in doc.pages:
        for ln in layout_mod.ordered_lines(page):
            if ln.kind == "heading":
                low = util.norm_space(ln.text).lower().rstrip(":")
                low_wo = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", low)
                if low_wo in REFERENCE_HEADINGS:
                    in_refs = True
                    continue
                if in_refs:
                    if _looks_appendix_heading(ln.text):
                        in_refs = False
                        continue
                    if _looks_like_reference(ln.text):
                        ln.kind = "reference"
                        continue
                    in_refs = False
                continue
            if in_refs and ln.kind == "body":
                ln.kind = "reference"


def _looks_appendix_heading(text: str) -> bool:
    low = util.norm_space(text).lower()
    if low.startswith(("appendix", "appendices", "supplementary material", "acknowledg")):
        return True
    words = low.split()
    return len(words) <= 9 and not re.search(r"\d{4}|,|\.\s*$", low)


def _looks_like_reference(text: str) -> bool:
    if re.search(r"\b(19|20)\d{2}[a-z]?\b", text):
        return True
    if text.rstrip().endswith("-"):
        return True
    if len(re.findall(r"\b[A-Z]\.", text)) >= 2:
        return True
    return False


# --------------------------------------------------------------------------- #
# builder
# --------------------------------------------------------------------------- #


class _Builder:
    def __init__(self, doc: Document, body: float, tables: List[Table]) -> None:
        self.doc = doc
        self.body = body
        self.tables = tables
        self.blocks: List[Block] = []
        self.sections: List[Dict[str, Any]] = []
        self.section_stack: List[Dict[str, Any]] = []
        self.current_section: Optional[Dict[str, Any]] = None
        self.buf: List[Line] = []
        self.buf_kind = ""
        self.emitted_tables: set = set()
        self.page_bases: Dict[int, Dict[int, float]] = {}
        self.last_block: Optional[Block] = None
        self.dehyphenated = 0

    # -- setup ---------------------------------------------------------- #
    def run(self) -> None:
        for page in self.doc.pages:
            self.page_bases[page.number] = _column_bases(page, self.body)
            for oi, ln in enumerate(layout_mod.ordered_lines(page)):
                ln.read_order = oi
                self._consume(ln)
            self._flush()
            self._add_orphan_tables(page)
        self._flush()

    # -- consume -------------------------------------------------------- #
    def _consume(self, ln: Line) -> None:
        if ln.kind == "table":
            self._flush()
            self._emit_table_line(ln)
            return
        if ln.kind in ("header", "footer", "footnote", "marginal", "rotated", "empty"):
            self._buffer(ln, ln.kind)
            return
        if ln.kind == "heading":
            self._buffer(ln, "heading")
            return
        if ln.kind in ("caption", "equation"):
            self._buffer(ln, ln.kind)
            return
        if ln.kind == "title":
            self._buffer(ln, "title")
            return
        if ln.kind == "front":
            self._buffer(ln, "front")
            return
        # body / reference
        kind = "reference" if ln.kind == "reference" else "paragraph"
        if self.buf and self.buf_kind == kind and self._continues(self.buf[-1], ln, kind):
            self.buf.append(ln)
            return
        self._flush()
        self.buf = [ln]
        self.buf_kind = kind

    def _continues(self, prev: Line, cur: Line, kind: str) -> bool:
        if prev.page != cur.page:
            return False
        if prev.column != cur.column:
            return False
        gap = cur.y0 - prev.y1
        size = max(6.0, cur.size)
        if gap > 1.15 * size:
            return False
        if gap < -1.6 * size:
            return False
        if kind == "paragraph" and BULLET_RE.match(cur.text):
            return False
        if kind == "reference":
            if prev.native_block >= 0 and cur.native_block >= 0 and prev.native_block != cur.native_block:
                return False
            if prev.native_block < 0 or cur.native_block < 0:
                base = self.page_bases.get(cur.page, {}).get(cur.column, cur.x0)
                if cur.x0 <= base + 0.35 * size and not prev.text.rstrip().endswith((",", "-", ";")):
                    return False
        if prev.native_block >= 0 and cur.native_block >= 0 and prev.native_block != cur.native_block:
            return gap <= 0.5 * size
        base = self.page_bases.get(cur.page, {}).get(cur.column, cur.x0)
        indent_cur = cur.x0 - base
        indent_prev = prev.x0 - base
        if indent_cur > 0.9 * size and indent_prev < 0.35 * size and gap > 0.12 * size:
            return False
        return True

    # -- buffering & flushing ------------------------------------------ #
    def _buffer(self, ln: Line, kind: str) -> None:
        if self.buf and self.buf_kind == kind and self._compatible_buffer(ln, kind):
            self.buf.append(ln)
            return
        self._flush()
        self.buf = [ln]
        self.buf_kind = kind

    def _compatible_buffer(self, ln: Line, kind: str) -> bool:
        prev = self.buf[-1]
        if prev.page != ln.page:
            return False
        gap = ln.y0 - prev.y1
        size = max(6.0, ln.size)
        if kind == "heading":
            return gap <= 0.55 * size and (
                prev.native_block == ln.native_block or gap <= 0.2 * size
                or (len(prev.text) <= 6 and prev.text.rstrip(".").replace(".", "").isdigit())
            )
        if kind == "caption":
            return gap <= 0.4 * size
        if kind == "equation":
            return gap <= 1.35 * size and (prev.native_block == ln.native_block or gap <= 1.0 * size)
        if kind == "title":
            return gap <= 0.6 * size
        if kind == "front":
            return gap <= 0.45 * size
        return gap <= 0.8 * size

    def _flush(self) -> None:
        if not self.buf:
            self.buf_kind = ""
            return
        kind = self.buf_kind
        lines = self.buf
        self.buf = []
        self.buf_kind = ""
        if kind == "heading":
            self._make_heading(lines)
        elif kind == "caption":
            self._make_caption(lines)
        elif kind == "equation":
            self._make_block(lines, "equation")
        elif kind == "reference":
            self._make_block(lines, "reference")
        elif kind in ("paragraph", "title", "front"):
            self._make_block(lines, kind)
        elif kind in ("header", "footer", "footnote", "marginal", "rotated"):
            self._make_block(lines, kind)

    def _make_block(self, lines: List[Line], kind: str) -> Block:
        if kind == "equation":
            text, raw, number = _equation_text(lines)
        else:
            text = _join_lines(lines)
            raw, number = text, ""
        block = Block(
            page=lines[0].page,
            id=0,
            kind=kind,
            text=text,
            x0=min(l.x0 for l in lines), y0=min(l.y0 for l in lines),
            x1=max(l.x1 for l in lines), y1=max(l.y1 for l in lines),
            column=lines[0].column,
            lines=list(lines),
            section=self._section_path(),
            order=float(lines[0].read_order if lines[0].read_order >= 0 else lines[0].seq),
        )
        if kind == "equation":
            block.extra = {"number": number, "text_raw": raw}
        if kind in ("paragraph", "reference") and self.last_block is not None:
            prev = self.last_block
            if (prev.page == block.page - 1 and prev.kind == "paragraph"
                    and prev.text and block.text and prev.text[-1] not in ".!?:;）)”\"'"
                    and block.text[0].islower()):
                block.extra["continued_from"] = prev.locator
        self.blocks.append(block)
        self.last_block = block
        if self.current_section is not None and kind in ("paragraph", "reference", "equation", "title", "front"):
            self.current_section.setdefault("_blocks", []).append(block)
        return block

    def _make_heading(self, lines: List[Line]) -> None:
        text = _join_lines(lines, dehyphenate=False)
        level, number = _heading_level(lines[0], self.body)
        # repeated identical labels (e.g. a figure title on consecutive pages)
        # must not open a second section with the same name
        if (self.current_section is not None
                and util.match_norm(self.current_section["heading"]) == util.match_norm(text)
                and self.current_section["level"] == level):
            block = self._make_block(lines, "paragraph")
            block.section = self._section_path()
            return
        block = self._make_block(lines, "heading")
        block.level = level
        block.extra = {"number": number}
        title = text
        if number:
            title = text[len(number):].strip(" .:	") or text
        block.extra["title"] = title
        path_parts = []
        while self.section_stack and self.section_stack[-1]["level"] >= level:
            self.section_stack.pop()
        path_parts = [s["title"] for s in self.section_stack] + [title]
        block.section = " / ".join(path_parts)
        section = {
            "heading": text,
            "title": title,
            "level": level,
            "number": number,
            "locator": "",
            "parent": " / ".join(s["title"] for s in self.section_stack),
            "paragraphs": [],
            "_heading_block": block,
            "_blocks": [],
        }
        self.sections.append(section)
        self.section_stack.append(section)
        self.current_section = section

    def _section_path(self) -> str:
        if not self.section_stack:
            return ""
        return " / ".join(s["title"] for s in self.section_stack)

    def _make_caption(self, lines: List[Line]) -> None:
        text = _join_lines(lines)
        block = self._make_block(lines, "caption")
        m = CAPTION_FIG_RE.match(text)
        if m:
            block.extra = {"label": "Figure %s" % m.group(2), "object": "figure", "caption": m.group(3)}
        else:
            m = CAPTION_TAB_RE.match(text)
            if m:
                block.extra = {"label": "Table %s" % m.group(2), "object": "table", "caption": m.group(3)}
        if self.current_section is not None:
            self.current_section.setdefault("_blocks", []).append(block)

    def _emit_table_line(self, ln: Line) -> None:
        ti = self.doc.pages[ln.page - 1].layouts.get("table_seq", {}).get(ln.seq)
        if ti is None:
            return
        table = self.tables[ti] if ti < len(self.tables) else None
        if table is None or id(table) in self.emitted_tables:
            return
        self._emit_table(table, float(ln.read_order if ln.read_order >= 0 else ln.seq))

    def _emit_table(self, table: Table, order: float) -> None:
        if id(table) in self.emitted_tables:
            return
        self.emitted_tables.add(id(table))
        block = Block(page=table.page, id=0, kind="table",
                      text=_table_markdown(table),
                      x0=table.bbox[0], y0=table.bbox[1], x1=table.bbox[2], y1=table.bbox[3],
                      column=_column_at(table.bbox, self.doc.pages[table.page - 1]),
                      section=self._section_path(), order=order)
        block.extra = {"caption": table.caption, "reliable": table.reliable,
                       "n_rows": len(table.rows), "n_cols": max((len(r) for r in table.rows), default=0)}
        self.blocks.append(block)
        self.last_block = block
        if self.current_section is not None:
            self.current_section.setdefault("_blocks", []).append(block)

    def _add_orphan_tables(self, page: Page) -> None:
        for ti, table in enumerate(self.tables):
            if table.page != page.number or id(table) in self.emitted_tables:
                continue
            order = 1e6
            for ln in page.lines:
                if ln.y0 >= table.bbox[3] and ln.kind not in ("header", "footer"):
                    order = float(ln.read_order if ln.read_order >= 0 else ln.seq)
                    break
            self._emit_table(table, order)

    # -- serialize ------------------------------------------------------ #
    def serialize(self) -> Dict[str, Any]:
        by_page: Dict[int, List[Block]] = {}
        for b in self.blocks:
            by_page.setdefault(b.page, []).append(b)
        for page_no, items in by_page.items():
            items.sort(key=lambda b: (b.order, b.x0))
            for i, b in enumerate(items, start=1):
                b.id = i
        self.blocks.sort(key=lambda b: (b.page, b.id))
        sections = []
        for sec in self.sections:
            heading_block = sec["_heading_block"]
            sec_payload = {
                "heading": sec["heading"],
                "title": sec["title"],
                "level": sec["level"],
                "number": sec["number"],
                "locator": heading_block.locator,
                "parent": sec["parent"],
                "paragraphs": [{"text": b.text, "locator": b.locator}
                               for b in sec["_blocks"] if b.kind in ("paragraph", "reference")],
            }
            sections.append(sec_payload)
        payload = {
            "blocks": [b.to_dict() for b in self.blocks],
            "sections": sections,
            "outline": _outline(sections),
            "sections_flat": [{"heading": s["heading"], "level": s["level"], "locator": s["locator"]}
                              for s in sections],
            "stats": {
                "n_pages": self.doc.n_pages,
                "n_blocks": len(self.blocks),
                "n_paragraphs": sum(1 for b in self.blocks if b.kind == "paragraph"),
                "n_sections": len(sections),
                "dehyphenated_lines": _count_dehyphenated(self.blocks),
            },
            "warnings": [],
        }
        for t in self.tables:
            for b in self.blocks:
                if (b.kind == "table" and b.page == t.page
                        and abs(b.x0 - t.bbox[0]) < 2.0 and abs(b.y0 - t.bbox[1]) < 2.0):
                    t.locator = b.locator
                    break
        return payload


# --------------------------------------------------------------------------- #
# join / basics
# --------------------------------------------------------------------------- #


KEEP_HYPHEN_WORDS = {
    "self", "multi", "non", "pre", "post", "well", "state", "end", "long", "short",
    "high", "low", "fine", "co", "re", "de", "anti", "semi", "sub", "super", "cross",
    "off", "on", "in", "out", "up", "open", "closed", "real", "full", "half",
    "part", "time", "task", "data", "model", "word", "token", "sentence", "sequence",
    "layer", "feed", "point", "feature", "zero", "one", "two", "three", "few", "many",
    "large", "small", "deep", "bidirectional", "unsupervised", "supervised", "machine",
    "human", "rule", "graph", "text", "image", "video", "speech", "language", "neural",
    "network", "training", "test", "source", "target", "encoder", "decoder", "attention",
    "input", "output", "left", "right", "single", "double", "domain", "event", "named",
    "entity", "knowledge", "question", "answer", "english", "chinese", "french", "german",
    "class", "label", "error", "score", "benchmark", "dataset", "corpus", "pretrained",
}
AMBIGUOUS_PREFIXES = {"re", "co", "de", "in", "on", "off", "up", "out"}


def _join_lines(lines: List[Line], dehyphenate: bool = True) -> str:
    parts: List[str] = []
    for ln in lines:
        text = util.norm_space(ln.text)
        if not text:
            continue
        parts.append(text)
    out = ""
    for i, part in enumerate(parts):
        if not out:
            out = part
            continue
        if dehyphenate and out.endswith("-") and not out.endswith(("--", "- ")):
            prev_word = re.split(r"\s", out[:-1])[-1]
            right = part.split()[0] if part.split() else ""
            keep = False
            if right and right[0].islower() and "-" not in right and prev_word.isalpha():
                low = prev_word.lower()
                if low in KEEP_HYPHEN_WORDS:
                    keep = True
                elif low in AMBIGUOUS_PREFIXES and right[0] in "aeiou":
                    keep = True
            if keep:
                out = out + part
                continue
            if (right and right[0].islower() and "-" not in right and len(prev_word) >= 2
                    and prev_word.isalpha()):
                out = out[:-1] + part
                continue
        out = out + " " + part
    return util.norm_space(out)


def _count_dehyphenated(blocks: List[Block]) -> int:
    n = 0
    for b in blocks:
        if b.kind not in ("paragraph", "reference"):
            continue
        for a, c in zip(b.lines, b.lines[1:]):
            if a.text.rstrip().endswith("-") and c.text.lstrip()[:1].islower():
                n += 1
    return n


def _equation_text(lines: List[Line]) -> Tuple[str, str, str]:
    """Render a display equation with explicit ^/_ markers for super/subscripts.

    The raw (marker-free) text is kept separately so verbatim verification can
    still be done against the PDF text layer.  Nothing is inferred that is not
    encoded in a run's size/baseline/flags.
    """
    number = ""
    rendered: List[str] = []
    raws: List[str] = []
    for ln in lines:
        text = util.norm_space(ln.text)
        m = EQ_NUM_ONLY_RE.match(text)
        if m:
            number = m.group(0).strip("()[]{} ")
            continue
        m2 = EQ_NUM_RE.search(text)
        if m2 and len(text) < 300:
            number = m2.group(1)
            text = text[:m2.start()].strip()
        if not text:
            continue
        raws.append(text)
        rendered.append(_scripted_line(ln))
    return " ".join([r for r in rendered if r]).strip(), " ".join(raws).strip(), number


def _scripted_line(line: Line) -> str:
    base = line.baseline
    size = max(6.0, line.size)
    groups: List[Dict[str, Any]] = []

    def script_type(run: Any) -> str:
        small = run.size < size * 0.92
        if small and run.baseline is not None and run.baseline < base - 0.10 * size:
            return "sup"
        if small and run.baseline is not None and run.baseline > base + 0.10 * size:
            return "sub"
        return "norm"

    for run in sorted(line.runs, key=lambda r: (r.x0, r.seq)):
        text = run.text
        if not text.strip():
            continue
        if EQ_NUM_ONLY_RE.match(util.norm_space(text)):
            continue
        kind = script_type(run)
        if groups and groups[-1]["kind"] == kind and run.x0 - groups[-1]["x1"] <= 0.6 * size:
            groups[-1]["text"] += text
            groups[-1]["x1"] = run.x1
        else:
            groups.append({"kind": kind, "text": text, "x0": run.x0, "x1": run.x1})
    out: List[str] = []
    prev_x1 = None
    for g in groups:
        piece = g["text"].strip()
        if not piece:
            continue
        if out and prev_x1 is not None and g["x0"] - prev_x1 > 0.18 * size and not out[-1].endswith(("^", "_")):
            out.append(" ")
        if g["kind"] == "sup":
            out.append("^" + ("{" + piece + "}" if len(piece) > 1 else piece))
        elif g["kind"] == "sub":
            out.append("_" + ("{" + piece + "}" if len(piece) > 1 else piece))
        else:
            out.append(g["text"])
        prev_x1 = g["x1"]
    return "".join(out).strip()


def _column_bases(page: Page, body: float) -> Dict[int, float]:
    bases: Dict[int, float] = {}
    for col in range(-1, max(1, page.layouts.get("n_cols", 1))):
        xs = [ln.x0 for ln in page.lines if ln.column == col and ln.text.strip()
              and 0.85 * body <= ln.size <= 1.15 * body]
        if xs:
            bases[col] = util.quantile(xs, 0.12, min(xs))
    all_xs = [ln.x0 for ln in page.lines if ln.text.strip()]
    left = page.layouts.get("text_left") or util.quantile(all_xs, 0.05, 0.0)
    bases[-1] = left
    bases.setdefault(0, left)
    return bases


def _heading_level(line: Line, body: float) -> Tuple[int, str]:
    text = util.norm_space(line.text)
    low = text.lower().rstrip(":")
    low_wo = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", low)
    m = SECTION_NUM_RE.match(text)
    if m:
        number = m.group(1)
        return min(4, number.count(".") + 1), number
    if low_wo in KNOWN_TOP:
        return KNOWN_TOP[low_wo], ""
    if low_wo.startswith(("appendix", "appendices")):
        return 1, ""
    if APPENDIX_RE.match(text):
        return 1, text.split()[0].rstrip(".")
    if line.size >= body * 1.22 or (text.isupper() and len(text.split()) <= 8):
        return 1, ""
    if line.size >= body * 1.06 or line.bold:
        return 2, ""
    return 3, ""


def _outline(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    roots: List[Dict[str, Any]] = []
    stack: List[Tuple[int, Dict[str, Any]]] = []
    for sec in sections:
        node = {"heading": sec["heading"], "level": sec["level"], "locator": sec["locator"], "children": []}
        while stack and stack[-1][0] >= sec["level"]:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(node)
        else:
            roots.append(node)
        stack.append((sec["level"], node))
    return roots


def _column_at(bbox: List[float], page: Page) -> int:
    cols = page.layouts.get("columns") or []
    if len(cols) <= 1:
        return 0
    xc = (bbox[0] + bbox[2]) / 2.0
    for i, b in enumerate(page.layouts.get("boundaries") or []):
        if xc >= b:
            return i + 1
    return 0


def _table_markdown(table: Table) -> str:
    rows = table.rows
    if not rows:
        return table.caption or ""
    width = max(len(r) for r in rows)
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |"]
    lines.append("|" + "|".join([" --- "] * width) + "|")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    text = "\n".join(lines)
    if table.caption:
        text = table.caption + "\n" + text
    return text


# --------------------------------------------------------------------------- #
# post-processing payload sections
# --------------------------------------------------------------------------- #


def _metadata(doc: Document, payload: Dict[str, Any], body: float) -> Dict[str, Any]:
    page = doc.pages[0] if doc.pages else None
    blocks = payload.get("blocks") or []
    meta: Dict[str, Any] = {
        "title": "", "authors": [], "authors_raw": "", "affiliations": [],
        "abstract": "", "keywords": [], "identifiers": {}, "page_size": [], "pdf_info": {},
    }
    if page is not None:
        meta["page_size"] = [round(page.width, 1), round(page.height, 1)]
    meta["pdf_info"] = {k: v for k, v in (doc.metadata or {}).items() if v}
    if page is None:
        return meta
    title_blocks = [b for b in blocks if b["page"] == 1 and b["kind"] == "title"]
    meta["title"] = " ".join(b["text"] for b in title_blocks).strip()
    title_bottom = max((b["bbox"][3] for b in title_blocks), default=0.0)
    abstract_y = None
    for b in blocks:
        if b["page"] == 1 and b["kind"] == "heading":
            low = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", b["text"].strip().lower())
            if low.startswith("abstract") or low.startswith("summary"):
                abstract_y = b["bbox"][1]
                break
    region = [
        ln for ln in page.lines
        if ln.kind not in ("title", "header", "footer", "rotated", "marginal", "footnote", "table")
        and ln.y0 > title_bottom - 2.0 and (abstract_y is None or ln.y0 < abstract_y)
    ]
    if region:
        max_size = max((ln.size for ln in region), default=0.0)
        name_lines = [ln for ln in region if ln.size >= max_size * 0.94 and not _looks_affiliation(ln.text)]
        if name_lines:
            meta["authors_raw"] = " ".join(ln.text.strip() for ln in name_lines)
            meta["authors"] = _split_authors(meta["authors_raw"])
            name_y = min(ln.y0 for ln in name_lines)
            for b in blocks:
                if b["page"] == 1 and b["kind"] == "front" and b["bbox"][1] <= name_y + 1 <= b["bbox"][3] + 1:
                    meta["authors_locator"] = b["locator"]
                    break
        affiliations = []
        for ln in region:
            if _looks_affiliation(ln.text) and ln.text.strip() not in affiliations:
                affiliations.append(ln.text.strip())
        meta["affiliations"] = affiliations[:12]
    first_page_text = util.norm_space(" ".join(ln.text for ln in page.lines))
    if not meta["title"]:
        info_title = str((doc.metadata or {}).get("title") or "").strip()
        meta["title"] = info_title
        meta["title_source"] = "pdf metadata" if info_title else "not recovered"
    else:
        meta["title_source"] = "font-size heuristic on page 1"
    abstract_secs = [s for s in (payload.get("sections") or [])
                     if s["title"].lower() in ("abstract", "summary")]
    if abstract_secs:
        meta["abstract"] = " ".join(p["text"] for p in abstract_secs[0]["paragraphs"]).strip()
        meta["abstract_locator"] = abstract_secs[0]["locator"]
    arx = re.search(r"arXiv:\s*([0-9]{4}\.[0-9]{4,5})(v\d+)?", first_page_text)
    if arx:
        meta["identifiers"]["arxiv"] = arx.group(1) + (arx.group(2) or "")
    doi = re.search(r"\b(10\.\d{4,9}/\S+)", first_page_text)
    if doi:
        meta["identifiers"]["doi"] = doi.group(1).rstrip(".,;)")
    for line in page.lines:
        low = util.norm_space(line.text).lower()
        if low.startswith(("keywords", "index terms", "key words")):
            raw = re.sub(r"^[^:]*:", "", line.text).strip()
            meta["keywords"] = [k.strip() for k in re.split(r"[;,]", raw) if k.strip()]
    return meta


def _looks_affiliation(text: str) -> bool:
    low = text.lower()
    keys = ("university", "universität", "department", "institute", "institut", "college",
            "school of", "faculty", "laboratory", "lab", "google", "microsoft", "research",
            "inc.", "corp", "ltd", "@", "http", "abstract")
    return any(k in low for k in keys)


def _split_authors(raw: str) -> List[str]:
    if not raw:
        return []
    cleaned = re.sub(r"[\u2217\u2020\u2021\u00a7\u00b6*†‡§¶]", "", raw)
    cleaned = re.sub(r"\d+(?:,\d+)*", "", cleaned)
    parts = re.split(r"\s*,\s*|\s{2,}|\s*;\s*|\s+and\s+", cleaned)
    out: List[str] = []
    for p in parts:
        p = p.strip(" .")
        if not p or not re.search(r"[A-Za-z]", p):
            continue
        toks = p.split()
        if len(toks) >= 4 and all(t[:1].isupper() for t in toks):
            names = []
            i = 0
            while i < len(toks):
                if i + 2 < len(toks) and re.fullmatch(r"[A-Z]\.", toks[i + 1]):
                    names.append(" ".join(toks[i:i + 3]))
                    i += 3
                elif i + 1 < len(toks):
                    names.append(toks[i] + " " + toks[i + 1])
                    i += 2
                else:
                    names.append(toks[i])
                    i += 1
            out.extend(names)
        elif len(toks) <= 6:
            out.append(p)
        else:
            out.append(p)
    seen = set()
    deduped = []
    for name in out:
        key = name.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(name)
    return deduped


def _figures(doc: Document, blocks: List[Dict[str, Any]], tables: List[Table]) -> Tuple[List[Figure], List[Table]]:
    figures: List[Figure] = []
    table_captions: Dict[int, List[Dict[str, Any]]] = {}
    for b in blocks:
        if b["kind"] != "caption":
            continue
        label = str(b.get("extra", {}).get("label") or "")
        page = doc.pages[b["page"] - 1]
        if label.startswith("Figure"):
            images = _images_near(page, b["bbox"])
            fig = Figure(page=b["page"], bbox=images or b["bbox"], caption=b["text"], label=label,
                         locator=b["locator"], kind="raster" if images else "caption-only")
            if not images:
                fig.uncertainties.append("figure graphic is vector art or could not be bounded; caption only")
            figures.append(fig)
        elif label.startswith("Table"):
            table_captions.setdefault(b["page"], []).append(b)
    # images without any caption (large ones only)
    caption_boxes = [b["bbox"] for b in blocks if b["kind"] == "caption"]
    for page in doc.pages:
        captioned = [f.bbox for f in figures if f.page == page.number]
        for im in page.images:
            box = [im.x0, im.y0, im.x1, im.y1]
            area = max(0.0, (im.x1 - im.x0)) * max(0.0, (im.y1 - im.y0))
            if area < 0.035 * page.width * page.height:
                continue
            if any(_boxes_close(box, c) for c in captioned):
                continue
            if any(_boxes_close(box, c, tol=45.0) for c in caption_boxes):
                continue
            figures.append(Figure(page=page.number, bbox=[round(im.x0, 1), round(im.y0, 1), round(im.x1, 1), round(im.y1, 1)],
                                  caption="", label="", locator="", kind="raster",
                                  uncertainties=["no caption found for this image"]))
    extra_tables: List[Table] = []
    for page_no, caps in table_captions.items():
        page = doc.pages[page_no - 1]
        for cap in caps:
            label = str(cap.get("extra", {}).get("label") or "")
            matched = any(t.page == page_no and (t.caption == cap["text"] or _boxes_close(cap["bbox"], t.bbox))
                          for t in tables)
            if matched:
                continue
            if not _near_rule(page, cap["bbox"]):
                continue
            extra_tables.append(Table(page=page_no, bbox=cap["bbox"], rows=[], caption=cap["text"],
                                      locator=cap["locator"], reliable=False, method="caption-only",
                                      uncertainties=["table caption present but no grid was recovered"]))
    figures.sort(key=lambda f: (f.page, f.bbox[1], f.bbox[0]))
    return figures, extra_tables


def _near_rule(page: Page, bbox: List[float], max_dist: float = 170.0) -> bool:
    for r in page.rules:
        if not r.horizontal or (r.x1 - r.x0) < 0.25 * page.width:
            continue
        if r.x1 < bbox[0] or r.x0 > bbox[2]:
            continue
        if bbox[3] - 4 <= r.y0 <= bbox[3] + max_dist or bbox[1] - max_dist <= r.y0 <= bbox[1] + 4:
            return True
    return False


def _images_near(page: Page, bbox: List[float]) -> List[float]:
    best: List[float] = []
    for im in page.images:
        if im.x1 < bbox[0] - 20 or im.x0 > bbox[2] + 20:
            continue
        if im.y1 <= bbox[1] + 6 and bbox[1] - im.y1 <= 160:
            best = _union(best, [im.x0, im.y0, im.x1, im.y1])
        elif im.y0 >= bbox[3] - 6 and im.y0 - bbox[3] <= 100:
            best = _union(best, [im.x0, im.y0, im.x1, im.y1])
    return [round(v, 1) for v in best] if best else []


def _union(a: List[float], b: List[float]) -> List[float]:
    if not a:
        return list(b)
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _boxes_close(a: List[float], b: List[float], tol: float = 25.0) -> bool:
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol and abs(a[2] - b[2]) < tol


def _tables(tables: List[Table], extra: List[Table]) -> List[Dict[str, Any]]:
    out = [t.to_dict() for t in tables] + [t.to_dict() for t in extra]
    out.sort(key=lambda t: (t["page"], t["bbox"][1], t["bbox"][0]))
    return out


def _references(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    refs = []
    for b in blocks:
        if b["kind"] != "reference":
            continue
        text = b["text"]
        m = REF_MARK_RE.match(text)
        index = ""
        raw = text
        if m:
            index = re.sub(r"[^\dA-Za-z]", "", m.group(0))
            raw = text[m.end():].strip()
        year = ""
        ym = re.search(r"\b(19|20)\d{2}[a-z]?\b", text)
        if ym:
            year = ym.group(0)
        refs.append({"index": index, "raw": raw, "text": text, "year": year, "locator": b["locator"]})
    return refs


def _equations(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for b in blocks:
        if b["kind"] != "equation":
            continue
        extra = b.get("extra") or {}
        text = b["text"]
        raw = str(extra.get("text_raw") or text)
        number = str(extra.get("number") or "")
        if not number:
            m = EQ_NUM_RE.search(text)
            if m:
                number = m.group(1)
                text = text[:m.start()].strip()
        uncertainties = []
        if any(ch in text for ch in MISSING_GLYPH_CHARS):
            uncertainties.append("missing glyphs in the text layer; the symbol cannot be trusted")
        if len(text) < 2:
            uncertainties.append("equation text layer almost empty")
        out.append({"locator": b["locator"], "page": b["page"], "number": number,
                    "text": text, "text_raw": raw,
                    "method": "text layer; ^/_ markers from run size+baseline, no LaTeX reconstruction",
                    "uncertainties": uncertainties})
    return out


def _footnotes(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"locator": b["locator"], "page": b["page"], "text": b["text"]}
            for b in blocks if b["kind"] == "footnote"]


def _headers_footers(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for b in blocks:
        if b["kind"] not in ("header", "footer"):
            continue
        key = (b["kind"], re.sub(r"\d+", "#", util.match_norm(b["text"])))
        entry = groups.setdefault(key, {"kind": b["kind"], "text": b["text"], "pages": [], "locators": []})
        if b["page"] not in entry["pages"]:
            entry["pages"].append(b["page"])
        entry["locators"].append(b["locator"])
    out = list(groups.values())
    for e in out:
        e["pages"].sort()
    out.sort(key=lambda e: (e["kind"], e["pages"][0] if e["pages"] else 0))
    return out


def _stats(doc: Document, payload: Dict[str, Any]) -> Dict[str, Any]:
    textless = [p.number for p in doc.pages if p.text_chars() == 0]
    chars = sum(sum(len(r.text) for r in p.runs) for p in doc.pages)
    return {
        "n_pages": doc.n_pages,
        "characters": chars,
        "textless_pages": textless,
        "backend": doc.backend,
        "backend_version": doc.backend_version,
        "n_tables": len(payload.get("tables") or []),
        "n_figures": len(payload.get("figures") or []),
        "n_equations": len(payload.get("equations") or []),
        "n_references": len(payload.get("references") or []),
        "n_footnotes": len(payload.get("footnotes") or []),
        "n_blocks": len(payload.get("blocks") or []),
    }


def _warnings(doc: Document, info: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    if doc.error:
        out.append(doc.error)
    warnings = [str(w) for w in (info.get("warnings") or [])]
    out.extend(warnings)
    for page in doc.pages:
        for w in page.warnings:
            out.append("page %d: %s" % (page.number, w))
    return out
