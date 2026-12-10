# -*- coding: utf-8 -*-
"""Layout analysis: visual lines -> column model -> reading order.

The deterministic guarantees this module provides:

* every character comes from a text run with a real bbox (nothing is invented);
* rotated margin stamps (arXiv watermarks) are separated from body text;
* running headers/footers are detected by margin band AND cross-page repetition,
  then recorded separately instead of being silently dropped;
* two-column (and simple three-column) reading order is rebuilt with explicit
  spanning-line "bands" instead of a naive y-sort, so left/right columns are
  never interleaved.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import util
from .model import Document, Line, Page, Run

HEADER_BAND = 0.082
FOOTER_BAND = 0.925
MARGIN_NUMBER_RE = re.compile(r"^[\s\-–—]*(\d{1,4}|[ivxlcdmIVXLCDM]{1,7})[\s\-–—]*$")


# --------------------------------------------------------------------------- #
# visual lines
# --------------------------------------------------------------------------- #


def build_lines(page: Page, body_hint: float = 10.0) -> List[Line]:
    if page.native_lines:
        lines = [_line_from_runs(group, page.number, body_hint, i) for i, group in enumerate(page.native_lines)]
    else:
        lines = _group_runs_into_lines(page.runs, page.number, body_hint)
    lines = [ln for ln in lines if ln.text.strip()]
    for i, ln in enumerate(lines):
        ln.seq = i
    page.lines = lines
    return lines


def _merge_fragments(page: Page, pl: PageLayout, body_size: float) -> None:
    """Re-join fragments of one visual line after column boundaries are known.

    PyMuPDF splits a line at a wide justified space; those fragments must be one
    line again, but a fragment pair that straddles a detected column gutter must
    stay separate.
    """
    ordered = sorted(page.lines, key=lambda l: (l.baseline, l.x0, l.seq))
    out: List[Line] = []
    for ln in ordered:
        target = None
        is_eqnum = bool(re.match(r"^[\(\[\{]\s*\d{1,3}[a-z]?\s*[\)\]\}]$", ln.text.strip()))
        for cand in reversed(out[-8:]):
            size = max(6.0, min(cand.size, ln.size))
            if abs(cand.baseline - ln.baseline) > 0.35 * size:
                continue
            gap = ln.x0 - cand.x1
            max_gap = 0.55 * page.width if is_eqnum else 2.2 * size
            if gap < -0.8 * size or gap > max_gap:
                continue
            if any(cand.x1 - 0.5 <= b <= ln.x0 + 0.5 for b in pl.boundaries):
                continue
            v_overlap = min(cand.y1, ln.y1) - max(cand.y0, ln.y0)
            if v_overlap < 0.55 * min(cand.y1 - cand.y0, ln.y1 - ln.y0):
                continue
            target = cand
            break
        if target is None:
            out.append(ln)
            continue
        size = max(6.0, min(target.size, ln.size))
        gap = ln.x0 - target.x1
        joiner = " " if gap > 0.12 * size else ""
        target.text = target.text + joiner + ln.text
        target.x1 = max(target.x1, ln.x1)
        target.y0 = min(target.y0, ln.y0)
        target.y1 = max(target.y1, ln.y1)
        target.runs.extend(ln.runs)
        if ln.size > target.size:
            target.size = ln.size
    out.sort(key=lambda l: (l.y0, l.x0))
    for i, ln in enumerate(out):
        ln.seq = i
    page.lines = out
    page.native_lines = []


def _line_from_runs(runs: List[Run], page_no: int, body_hint: float, seq: int) -> Line:
    text, x0, x1 = util.collapse_runs(runs)
    size = _weighted_size(runs, body_hint)
    baselines = [r.baseline for r in runs if r.baseline is not None]
    baseline = util.median(baselines, util.median([r.y1 for r in runs], 0.0))
    y0 = min(r.y0 for r in runs)
    y1 = max(r.y1 for r in runs)
    bold = _is_bold(runs, text)
    dirv = runs[0].dir if runs else (1.0, 0.0)
    native_block = runs[0].native_block if runs else -1
    return Line(page=page_no, text=text, x0=x0, y0=y0, x1=x1, y1=y1, size=size,
                baseline=baseline, runs=runs, seq=seq, bold=bold, dir=dirv,
                native_block=native_block)


def _group_runs_into_lines(runs: List[Run], page_no: int, body_hint: float) -> List[Line]:
    usable = [r for r in runs if r.text and r.text.strip()]
    if not usable:
        return []
    sizes = [r.size for r in usable if r.size > 0]
    tol = max(1.0, 0.30 * util.median(sizes, body_hint))
    items = sorted(usable, key=lambda r: ((r.baseline if r.baseline is not None else r.yc), r.x0, r.seq))
    clusters: List[List[Run]] = []
    current: List[Run] = []
    base = None
    for r in items:
        b = r.baseline if r.baseline is not None else r.yc
        if current and base is not None and abs(b - base) <= tol:
            current.append(r)
        else:
            if current:
                clusters.append(current)
            current = [r]
            base = b
    if current:
        clusters.append(current)

    lines: List[Line] = []
    for cluster in clusters:
        cluster.sort(key=lambda r: (r.x0, r.seq))
        bucket: List[Run] = []
        prev = None
        for r in cluster:
            max_gap = 1.35 * max(6.0, r.size or body_hint)
            if prev is not None and r.x0 - prev.x1 > max_gap:
                lines.append(_line_from_runs(bucket, page_no, body_hint, len(lines)))
                bucket = []
            bucket.append(r)
            prev = r
        if bucket:
            lines.append(_line_from_runs(bucket, page_no, body_hint, len(lines)))
    return lines


def _weighted_size(runs: List[Run], default: float) -> float:
    pairs = [(r.size, len(r.text)) for r in runs if r.size and r.text]
    if not pairs:
        return default
    pairs.sort(key=lambda p: p[0])
    total = sum(n for _, n in pairs)
    acc = 0
    for size, n in pairs:
        acc += n
        if acc >= total / 2.0:
            return float(size)
    return float(pairs[-1][0])


def _is_bold(runs: List[Run], text: str) -> bool:
    bold_chars = sum(len(r.text) for r in runs if r.flags & 1)
    name_hint = any(
        any(k in (r.font or "").lower() for k in ("bold", "black", "heavy", "semibold", "-bd", "medi"))
        for r in runs
    )
    return (bold_chars >= max(1, len(text) * 0.6)) or name_hint


# --------------------------------------------------------------------------- #
# document pass
# --------------------------------------------------------------------------- #


@dataclass
class PageLayout:
    page: Page
    columns: List[Dict[str, float]] = field(default_factory=list)
    boundaries: List[float] = field(default_factory=list)
    two_col_top: float = 0.0
    text_left: float = 0.0
    text_right: float = 0.0
    header_lines: List[int] = field(default_factory=list)
    footer_lines: List[int] = field(default_factory=list)
    footnote_lines: List[int] = field(default_factory=list)
    marginal_lines: List[int] = field(default_factory=list)
    order: List[int] = field(default_factory=list)

    @property
    def n_cols(self) -> int:
        return max(1, len(self.columns))


def analyze(doc: Document) -> Dict[str, Any]:
    """Fill page.lines / page.layouts; return document-level layout stats."""
    body_hint = 10.0
    for page in doc.pages:
        build_lines(page, body_hint)
    body_size = estimate_body_size(doc)
    # preliminary columns let us re-join justified-space fragments without ever
    # crossing a column gutter, then the final geometry is measured again.
    prelim = {page.number: _analyze_page_columns(page, body_size, None) for page in doc.pages}
    for page in doc.pages:
        _merge_fragments(page, prelim[page.number], body_size)
    body_size = estimate_body_size(doc)
    doc.probe["body_size"] = body_size

    # pass 1: margins (repetition needs all pages) and rotation
    _classify_margins(doc, body_size)
    # pass 2: columns + reading order per page
    layouts: List[PageLayout] = []
    global_cols = _global_columns(doc, body_size)
    for page in doc.pages:
        pl = _analyze_page_columns(page, body_size, global_cols)
        layouts.append(pl)
        _classify_footnotes(page, pl, body_size)
        _order_page(page, pl)
        page.layouts = dict(page.layouts or {})
        page.layouts.update({
            "columns": pl.columns,
            "n_cols": pl.n_cols,
            "boundaries": pl.boundaries,
            "two_col_top": pl.two_col_top,
            "text_left": pl.text_left,
            "text_right": pl.text_right,
            "order": pl.order,
            "header_lines": [ln.seq for ln in page.lines if ln.kind == "header"],
            "footer_lines": [ln.seq for ln in page.lines if ln.kind == "footer"],
            "footnote_lines": [ln.seq for ln in page.lines if ln.kind == "footnote"],
            "marginal_lines": [ln.seq for ln in page.lines if ln.kind == "rotated"],
        })
    return {"body_size": body_size, "global_columns": global_cols,
            "pages": [{"page": p.page.number, "columns": p.columns, "n_cols": p.n_cols} for p in layouts]}


def estimate_body_size(doc: Document) -> float:
    counts: Dict[float, int] = {}
    for page in doc.pages:
        for line in page.lines:
            if not line.text:
                continue
            size = round(max(1.0, line.size) * 2.0) / 2.0
            if size < 5 or size > 40:
                continue
            counts[size] = counts.get(size, 0) + len(line.text)
    if not counts:
        return 10.0
    best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    return float(best[0][0])


def _text_area(page: Page, body_size: float) -> Tuple[float, float]:
    xs0 = [ln.x0 for ln in page.lines if ln.text and 0.85 * body_size <= ln.size <= 1.2 * body_size]
    xs1 = [ln.x1 for ln in page.lines if ln.text and 0.85 * body_size <= ln.size <= 1.2 * body_size]
    left = util.quantile(xs0, 0.03, 0.04 * page.width)
    right = util.quantile(xs1, 0.97, 0.96 * page.width)
    if right - left < 0.4 * page.width:
        left, right = 0.05 * page.width, 0.95 * page.width
    return left, right


def _is_rotated(line: Line) -> bool:
    dirv = line.dir or (1.0, 0.0)
    return abs(dirv[0]) < 0.85


def _margin_candidates(page: Page) -> Tuple[List[Line], List[Line]]:
    top, bottom = [], []
    for ln in page.lines:
        if not ln.text.strip() or _is_rotated(ln):
            continue
        if ln.y1 <= HEADER_BAND * page.height:
            top.append(ln)
        elif ln.y0 >= FOOTER_BAND * page.height:
            bottom.append(ln)
    return top, bottom


def _classify_margins(doc: Document, body_size: float) -> None:
    per_side: Dict[str, Dict[str, set]] = {"top": {}, "bottom": {}}
    cand: Dict[str, List[Tuple[int, Line]]] = {"top": [], "bottom": []}
    for page in doc.pages:
        top, bottom = _margin_candidates(page)
        for side, lines in (("top", top), ("bottom", bottom)):
            for ln in lines:
                key = _margin_key(ln.text)
                if not key:
                    continue
                per_side[side].setdefault(key, set()).add(page.number)
                cand[side].append((page.number, ln))
    threshold = 2 if doc.n_pages <= 6 else max(2, int(round(doc.n_pages * 0.15)))
    repeated = {side: {k for k, pages in m.items() if len(pages) >= threshold} for side, m in per_side.items()}

    for page in doc.pages:
        top, bottom = _margin_candidates(page)
        for ln in top:
            key = _margin_key(ln.text)
            if (key and key in repeated["top"]) or MARGIN_NUMBER_RE.match(ln.text) or _small_margin_line(ln, body_size):
                ln.kind = "header"
                page.layouts.setdefault("header_lines", []).append(ln.seq)
            elif _is_rotated(ln):
                ln.kind = "rotated"
                page.layouts.setdefault("marginal_lines", []).append(ln.seq)
        for ln in bottom:
            key = _margin_key(ln.text)
            if (key and key in repeated["bottom"]) or MARGIN_NUMBER_RE.match(ln.text):
                ln.kind = "footer"
                page.layouts.setdefault("footer_lines", []).append(ln.seq)
        # rotated text anywhere is never body text
        for ln in page.lines:
            if ln.kind == "body" and _is_rotated(ln):
                ln.kind = "rotated"
                page.layouts.setdefault("marginal_lines", []).append(ln.seq)


def _margin_key(text: str) -> str:
    s = util.match_norm(text)
    if len(s) < 2:
        return ""
    s = re.sub(r"\d+", "#", s)
    s = re.sub(r"[•·|]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) < 2 or len(s) > 90:
        return ""
    return s


def _small_margin_line(line: Line, body_size: float) -> bool:
    return line.size <= body_size * 0.82 and len(line.text.strip()) <= 48


def _global_columns(doc: Document, body_size: float) -> Optional[Dict[str, Any]]:
    """Most common column geometry across pages (normalised to page width)."""
    votes: Dict[int, List[Tuple[float, float]]] = {}
    for page in doc.pages:
        pl = _analyze_page_columns(page, body_size, None)
        if pl.n_cols >= 2:
            votes.setdefault(pl.n_cols, []).append((pl.text_left, pl.text_right))
    if not votes:
        return None
    n_cols = max(votes, key=lambda k: len(votes[k]))
    spans = votes[n_cols]
    left = util.median([s[0] for s in spans])
    right = util.median([s[1] for s in spans])
    return {"n_cols": n_cols, "text_left": left, "text_right": right}


def _analyze_page_columns(page: Page, body_size: float, global_cols: Optional[Dict[str, Any]]) -> PageLayout:
    text_left, text_right = _text_area(page, body_size)
    text_width = max(1.0, text_right - text_left)
    cand = [
        ln for ln in page.lines
        if ln.kind == "body" and ln.text.strip()
        and 0.88 * body_size <= ln.size <= 1.18 * body_size
        and 0.10 * text_width <= ln.width <= 0.62 * text_width
        and 0.055 * page.height <= ln.y0 <= 0.945 * page.height
    ]
    columns: List[Dict[str, float]] = []
    boundaries: List[float] = []
    if len(cand) >= 8:
        columns, boundaries = _detect_columns_from_lines(cand, text_width)
    if not columns:
        # A sparse page (few body lines, mostly a figure/table) is safer to read
        # top-to-bottom than to force it into the document-wide column geometry.
        columns = [{"x0": text_left, "x1": text_right, "mean": (text_left + text_right) / 2.0}]

    two_col_top = 0.0
    if len(columns) > 1 and cand:
        size_med = util.median([ln.size for ln in cand], 10.0)
        by_col: Dict[int, List[float]] = {i: [] for i in range(len(columns))}
        for ln in cand:
            idx = 0
            for b in boundaries:
                if ln.xc >= b:
                    idx += 1
            by_col[idx].append(ln.y0)
        for ln in sorted(cand, key=lambda l: (l.y0, l.x0)):
            y = ln.y0
            if all(any(abs(y - y2) <= 2.2 * size_med for y2 in by_col[i]) for i in range(len(columns))):
                two_col_top = y
                break
    return PageLayout(page=page, columns=columns, boundaries=boundaries, two_col_top=two_col_top,
                      text_left=text_left, text_right=text_right)


def _detect_columns_from_lines(cand: List[Line], text_width: float) -> Tuple[List[Dict[str, float]], List[float]]:
    """Detect columns from recurring left-edge peaks, not from averages.

    Scientific PDFs put body lines on two (sometimes three) distinct left
    margins.  A few centred front-matter lines must not move those margins, so
    the detection keeps only x0 values supported by many lines.
    """
    if len(cand) < 8:
        return [], []
    vals = sorted(cand, key=lambda ln: (ln.x0, ln.seq))
    tol = max(2.0, 0.015 * text_width)
    peaks: List[Dict[str, Any]] = []
    for ln in vals:
        x0 = ln.x0
        target = None
        for peak in peaks:
            if abs(peak["x"] - x0) <= tol:
                target = peak
                break
        if target is None:
            peaks.append({"x": x0, "members": [ln]})
        else:
            target["members"].append(ln)
    # indented continuations form a second peak a few points right of the
    # column start; merge such neighbours before deciding how many columns exist
    merged: List[Dict[str, Any]] = []
    for peak in sorted(peaks, key=lambda p: p["x"]):
        if merged and peak["x"] - merged[-1]["x"] <= 0.06 * text_width:
            merged[-1]["members"].extend(peak["members"])
            merged[-1]["x"] = min(merged[-1]["x"], peak["x"])
        else:
            merged.append({"x": peak["x"], "members": list(peak["members"])})
    peaks = merged
    min_count = max(3, int(0.12 * len(cand)))
    strong = [p for p in peaks if len(p["members"]) >= min_count]
    strong.sort(key=lambda p: p["x"])
    if len(strong) < 2:
        return [], []
    starts = [p["x"] for p in strong]
    gaps = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)]
    if any(g < 0.22 * text_width for g in gaps):
        return [], []
    median_size = util.median([ln.size for ln in cand], 10.0)
    columns: List[Dict[str, float]] = []
    for i, peak in enumerate(strong):
        x0 = peak["x"]
        members = peak["members"]
        x1 = util.quantile([ln.x1 for ln in members], 0.92, x0 + text_width / max(1, len(strong)))
        columns.append({"x0": x0, "x1": x1, "mean": x0})
    boundaries: List[float] = []
    for i in range(len(strong) - 1):
        boundary = columns[i + 1]["x0"] - max(2.0, 0.55 * median_size)
        if boundary <= columns[i]["x0"]:
            return [], []
        boundaries.append(boundary)
    return columns, boundaries


def _kmeans1d(values: List[float], k: int, iters: int = 30) -> Optional[List[Tuple[float, List[float]]]]:
    if len(values) < k:
        return None
    vals = sorted(values)
    means = [util.quantile(vals, (i + 0.5) / k) for i in range(k)]
    assign = [0] * len(vals)
    for _ in range(iters):
        changed = False
        for i, v in enumerate(vals):
            j = min(range(k), key=lambda t: abs(v - means[t]))
            if assign[i] != j:
                assign[i] = j
                changed = True
        for j in range(k):
            members = [v for v, a in zip(vals, assign) if a == j]
            if members:
                means[j] = sum(members) / len(members)
        if not changed:
            break
    groups: List[Tuple[float, List[float]]] = []
    for j in range(k):
        members = [v for v, a in zip(vals, assign) if a == j]
        if not members:
            return None
        groups.append((means[j], members))
    groups.sort(key=lambda g: g[0])
    return groups


# --------------------------------------------------------------------------- #
# footnotes
# --------------------------------------------------------------------------- #


def _classify_footnotes(page: Page, pl: PageLayout, body_size: float) -> None:
    text_width = max(1.0, pl.text_right - pl.text_left)
    bottom_start = 0.70 * page.height
    small = [ln for ln in page.lines if ln.kind == "body" and ln.y0 >= bottom_start
             and ln.width <= 0.99 * text_width]
    if not small:
        return
    marker = re.compile(r"^\s*(\d{1,2}|[*†‡§¶]|[a-z])(?=\s*[A-Z(\[])")
    rules_above = [r for r in page.rules if r.horizontal
                   and 0.05 * page.width <= (r.x1 - r.x0) <= 0.45 * page.width]
    for ln in small:
        if re.match(r"^\s*(Table|Figure|Fig\.)\s+[0-9IVX]", ln.text):
            continue
        short_rule = any(0 <= ln.y0 - r.y0 <= 0.05 * page.height and not (ln.x1 < r.x0 or ln.x0 > r.x1)
                         for r in rules_above)
        if short_rule and ln.y0 >= 0.70 * page.height and ln.size <= body_size * 1.05:
            ln.kind = "footnote"
    # continuation lines of a footnote block
    ordered = sorted([ln for ln in page.lines if ln.y0 >= bottom_start], key=lambda l: (l.y0, l.x0))
    prev = None
    for ln in ordered:
        if ln.kind != "body":
            prev = ln
            continue
        if prev is not None and prev.kind == "footnote" and prev.page == ln.page:
            gap = ln.y0 - prev.y1
            if gap <= 0.9 * max(6.0, ln.size) and ln.size <= body_size * 1.05 and ln.y0 < 0.90 * page.height:
                ln.kind = "footnote"
        prev = ln
    for ln in small:
        if ln.kind != "body":
            continue
        if marker.match(ln.text) and ln.y0 >= 0.75 * page.height and ln.size <= body_size * 1.02:
            ln.kind = "footnote"
        elif ln.y0 >= 0.90 * page.height and ln.size <= body_size * 0.98:
            ln.kind = "footer"
        elif ln.size <= body_size * 0.88 and ln.y0 >= 0.78 * page.height:
            ln.kind = "footnote"


# --------------------------------------------------------------------------- #
# reading order
# --------------------------------------------------------------------------- #


def _order_page(page: Page, pl: PageLayout) -> None:
    text_width = max(1.0, pl.text_right - pl.text_left)
    n_cols = len(pl.columns)
    for ln in page.lines:
        ln.column = _column_of(ln, pl, text_width, n_cols)
    ordered: List[Line] = []
    band: List[Line] = []
    marginal: List[Line] = []
    for ln in sorted(page.lines, key=lambda l: (l.y0, l.x0, l.seq)):
        if ln.kind in ("rotated", "marginal"):
            # a sideways arXiv stamp in the middle of a column must not split
            # the reading-order band; record it separately at the end
            marginal.append(ln)
            continue
        if ln.column < 0 or n_cols <= 1:
            ordered.extend(_flush_band(band, n_cols))
            band = []
            ordered.append(ln)
        else:
            band.append(ln)
    ordered.extend(_flush_band(band, n_cols))
    ordered.extend(marginal)
    pl.order = [ln.seq for ln in ordered]
    for seq, ln in enumerate(ordered):
        ln.block = 0  # filled by structure
    page.lines = sorted(page.lines, key=lambda l: l.seq)


def _flush_band(band: List[Line], n_cols: int) -> List[Line]:
    if not band:
        return []
    out: List[Line] = []
    for col in range(n_cols):
        members = [ln for ln in band if ln.column == col]
        members.sort(key=lambda l: (l.y0, l.x0, l.seq))
        out.extend(members)
    out.extend(sorted([ln for ln in band if ln.column is None or ln.column >= n_cols],
                      key=lambda l: (l.y0, l.x0, l.seq)))
    return out


def _column_of(line: Line, pl: PageLayout, text_width: float, n_cols: int) -> int:
    if line.kind in ("header", "footer", "rotated", "marginal"):
        return -1
    if n_cols <= 1:
        return 0
    if line.width > 0.72 * text_width:
        return -1
    if line.y1 <= pl.two_col_top + 0.5 * line.size:
        return -1
    xc = line.xc
    if xc <= pl.text_left or xc >= pl.text_right:
        return -1
    for b in pl.boundaries:
        if line.x0 < b - 1.0 and line.x1 > b + 1.0:
            return -1
    idx = 0
    for i, b in enumerate(pl.boundaries):
        if xc >= b:
            idx = i + 1
    return idx


def ordered_lines(page: Page) -> List[Line]:
    order = page.layouts.get("order")
    if not order:
        return sorted(page.lines, key=lambda l: (l.y0, l.x0))
    by_seq = {ln.seq: ln for ln in page.lines}
    return [by_seq[s] for s in order if s in by_seq]
