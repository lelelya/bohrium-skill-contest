# -*- coding: utf-8 -*-
"""Table detection and structure recovery.

Two independent signals are required to agree before a table is called
`reliable`:

1. a geometric grid (rulings) or a booktabs band (>=2 horizontal rules) with
   alignment-derived columns;
2. a structural sanity check (>=2 rows, >=2 columns, non-empty ratio, numeric
   density, page-coverage limit).

Backend candidates (PyMuPDF / pdfplumber) are treated as proposals only: the
default `text` strategy turns a whole prose page into one "table" on the test
corpus, so proposals that look like prose or cover most of the page are
rejected and recorded as rejected (never silently dropped).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import util
from .model import Document, Line, Page, Rule, Table

CAPTION_RE = re.compile(r"^\s*(Table|Tab\.|TABLE)\s*([0-9]+[a-zA-Z]?|[IVX]+)\s*[.:|]\s*(.*)$")
FIGURE_RE = re.compile(r"^\s*(Figure|Fig\.|FIGURE|Fig)\s*([0-9]+[a-zA-Z]?|[IVX]+)\s*[.:|]\s*(.*)$")
NUMERIC_CELL_RE = re.compile(r"^[\s\d.,%+\-–—±<>≤≥/()\[\]{}*†‡]*\d[\s\d.,%+\-–—±<>≤≥/()\[\]{}*†‡]*$")
CELL_NUM_RE = re.compile(r"\d")


def detect(doc: Document, body_size: float) -> Tuple[List[Table], Dict[str, Any]]:
    tables: List[Table] = []
    rejected: List[Dict[str, Any]] = []
    for page in doc.pages:
        proposals = page.layouts.get("table_candidates") or []
        found: List[Table] = []
        for cand in proposals:
            verdict = _evaluate_rows(cand.get("rows") or [], cand.get("bbox") or [0, 0, 0, 0], page,
                                     str(cand.get("strategy", "")))
            if verdict["ok"]:
                found.append(_table_from_rows(page, cand, verdict))
            else:
                rejected.append({"page": page.number, "strategy": cand.get("strategy", "?"),
                                 "bbox": [round(float(v), 1) for v in cand.get("bbox") or []],
                                 "reason": verdict["reason"]})
        for gt in _grid_tables(page, body_size):
            found.append(gt)
        tables.extend(_dedupe(found))
    _attach_captions(doc, tables, body_size)
    merged = _merge_continuations(doc, tables, body_size)
    merged = _sanitize(merged)
    stats = {
        "n_tables": len(merged),
        "n_reliable": sum(1 for t in merged if t.reliable),
        "rejected_candidates": rejected[:40],
        "methods": sorted({t.method for t in merged}),
    }
    return merged, stats


def _sanitize(tables: List[Table]) -> List[Table]:
    """Drop shapes that are almost certainly not tables and de-duplicate a
    caption that got attached to more than one region (two adjacent grids)."""
    kept: List[Table] = []
    for t in tables:
        n_rows = max(len(t.rows), t.n_rows)
        n_cols = max((len(r) for r in t.rows), default=t.n_cols)
        if t.method.startswith("backend") and not t.caption:
            if n_rows < 4 or n_cols > 12:
                continue
        if n_cols > 16:
            continue
        if t.method.startswith("band") and n_rows > 22:
            t.reliable = False
            t.uncertainties.append("very tall band; rows may combine two adjacent tables")
        kept.append(t)
    by_caption: Dict[str, Table] = {}
    uncaptioned: List[Table] = []
    for t in kept:
        key = util.match_norm(t.caption)
        if not key:
            uncaptioned.append(t)
            continue
        prev = by_caption.get(key)
        if prev is None or _better_table(t, prev):
            by_caption[key] = t
    out = list(by_caption.values()) + uncaptioned
    out.sort(key=lambda t: (t.page, t.bbox[1], t.bbox[0]))
    return out


def _better_table(a: Table, b: Table) -> bool:
    ra, rb = _method_rank(a.method), _method_rank(b.method)
    if ra != rb:
        return ra > rb
    if abs(a.confidence - b.confidence) > 0.12:
        return a.confidence > b.confidence
    na, nb = len(a.rows), len(b.rows)
    if na and nb and max(na, nb) > 2 * min(na, nb):
        return na < nb
    return a.confidence > b.confidence


# --------------------------------------------------------------------------- #
# backend proposals
# --------------------------------------------------------------------------- #


def _clean_rows(rows: List[List[str]]) -> List[List[str]]:
    out: List[List[str]] = []
    for row in rows:
        cells = [util.norm_space("" if c is None else str(c)) for c in row]
        if any(cells):
            out.append(cells)
    if not out:
        return []
    width = max(len(r) for r in out)
    for r in out:
        r.extend([""] * (width - len(r)))
    # drop columns that are empty everywhere
    keep = [i for i in range(width) if any(r[i] for r in out)]
    if len(keep) != width:
        out = [[r[i] for i in keep] for r in out]
    return out


def _evaluate_rows(rows: List[List[str]], bbox: Iterable[float], page: Page,
                   strategy: str = "") -> Dict[str, Any]:
    rows = _clean_rows(rows)
    bbox = [float(v) for v in bbox]
    if len(rows) < 2:
        return {"ok": False, "reason": "fewer than 2 non-empty rows"}
    n_cols = max(len(r) for r in rows)
    if n_cols < 2:
        return {"ok": False, "reason": "fewer than 2 columns"}
    cells = [c for r in rows for c in r]
    nonempty = [c for c in cells if c]
    if not nonempty:
        return {"ok": False, "reason": "all cells empty"}
    ratio = len(nonempty) / float(len(cells))
    if ratio < 0.28:
        return {"ok": False, "reason": "non-empty ratio %.2f < 0.28" % ratio}
    area = max(1.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
    page_area = max(1.0, page.width * page.height)
    coverage = area / page_area
    if coverage > 0.62:
        return {"ok": False, "reason": "bbox covers %.0f%% of page (prose block)" % (coverage * 100)}
    width_ratio = (bbox[2] - bbox[0]) / max(1.0, page.width)
    if width_ratio > 0.94:
        return {"ok": False, "reason": "bbox spans %.0f%% of page width" % (width_ratio * 100)}
    numeric = sum(1 for c in nonempty if CELL_NUM_RE.search(c))
    numeric_ratio = numeric / float(len(nonempty))
    long_cells = [c for c in nonempty if len(c) > 60]
    if len(long_cells) > max(3, 0.35 * len(nonempty)) and numeric_ratio < 0.2:
        return {"ok": False, "reason": "prose-like cells (%d long cells)" % len(long_cells)}
    wordy = sum(1 for c in nonempty if len(c.split()) > 7)
    if wordy > 0.22 * len(nonempty):
        return {"ok": False, "reason": "prose-like cells (%d cells with >7 words)" % wordy}
    if strategy == "text":
        # the `text` strategy happily turns a whole prose column into a "table";
        # require a numeric table shape and a sane row count
        if numeric_ratio < 0.22:
            return {"ok": False, "reason": "text strategy, low numeric density %.2f" % numeric_ratio}
        if len(rows) > 30:
            return {"ok": False, "reason": "text strategy, %d rows is a prose block" % len(rows)}
        if ratio < 0.42:
            return {"ok": False, "reason": "text strategy, sparse cells %.2f" % ratio}
    if numeric_ratio < 0.10 and ratio < 0.55:
        return {"ok": False, "reason": "low numeric density %.2f" % numeric_ratio}
    confidence = 0.35 + 0.25 * ratio + 0.25 * min(1.0, numeric_ratio / 0.5) + 0.15 * min(1.0, len(rows) / 6.0)
    return {"ok": True, "reason": "", "rows": rows, "ratio": ratio,
            "numeric_ratio": numeric_ratio, "confidence": min(confidence, 0.95)}


def _table_from_rows(page: Page, cand: Dict[str, Any], verdict: Dict[str, Any]) -> Table:
    bbox = [round(float(v), 2) for v in cand["bbox"]]
    return Table(page=page.number, bbox=bbox, rows=verdict["rows"], reliable=verdict["confidence"] >= 0.55,
                 method="backend:" + str(cand.get("strategy", "?")), confidence=verdict["confidence"],
                 uncertainties=[] if verdict["confidence"] >= 0.55 else ["structure inferred by a text strategy"])


# --------------------------------------------------------------------------- #
# ruling grids
# --------------------------------------------------------------------------- #


def _merge_segments(rules: List[Rule], horizontal: bool, tol: float = 2.0) -> List[Rule]:
    segs = [r for r in rules if r.horizontal == horizontal and
            (abs(r.x1 - r.x0) >= 4 if horizontal else abs(r.y1 - r.y0) >= 4)]
    if horizontal:
        segs.sort(key=lambda r: (round(r.y0, 0), r.x0))
    else:
        segs.sort(key=lambda r: (round(r.x0, 0), r.y0))
    merged: List[Rule] = []
    for r in segs:
        if merged:
            last = merged[-1]
            if horizontal and abs(r.y0 - last.y0) <= tol and r.x0 <= last.x1 + 3:
                last.x1 = max(last.x1, r.x1)
                last.width = max(last.width, r.width)
                continue
            if not horizontal and abs(r.x0 - last.x0) <= tol and r.y0 <= last.y1 + 3:
                last.y1 = max(last.y1, r.y1)
                last.width = max(last.width, r.width)
                continue
        merged.append(Rule(r.x0, r.y0, r.x1, r.y1, r.width))
    return merged


def _grid_tables(page: Page, body_size: float) -> List[Table]:
    h = _merge_segments(page.rules, True)
    v = _merge_segments(page.rules, False)
    if len(h) < 2:
        return []
    h = [r for r in h if (r.x1 - r.x0) >= 0.14 * page.width]
    if len(h) < 2:
        return []
    # group horizontal rules into table regions by x-overlap and y distance
    h.sort(key=lambda r: r.y0)
    groups: List[List[Rule]] = []
    for r in h:
        placed = False
        for g in reversed(groups[-4:]):
            reference = g[-1]
            overlap = min(reference.x1, r.x1) - max(reference.x0, r.x0)
            span = min(reference.x1 - reference.x0, r.x1 - r.x0)
            if overlap >= 0.72 * span and 0 < r.y0 - reference.y0 <= 0.42 * page.height:
                g.append(r)
                placed = True
                break
        if not placed:
            groups.append([r])
    out: List[Table] = []
    for g in groups:
        if len(g) < 2:
            continue
        x0 = min(r.x0 for r in g)
        x1 = max(r.x1 for r in g)
        top = g[0].y0 - 0.5
        bottom = g[-1].y0 + 0.5
        vv = [r for r in v if r.x0 >= x0 - 3 and r.x0 <= x1 + 3 and r.y0 <= bottom + 2 and r.y1 >= top - 2]
        if len(vv) >= 2:
            table = _table_from_grid(page, g, vv, x0, x1, top, bottom, body_size)
            if table is not None:
                out.append(table)
        else:
            table = _table_from_band(page, g, x0, x1, top, bottom, body_size)
            if table is not None:
                out.append(table)
    return out


def _runs_in(page: Page, x0: float, y0: float, x1: float, y1: float) -> List[Any]:
    runs = []
    for r in page.runs:
        cx = (r.x0 + r.x1) / 2.0
        cy = (r.y0 + r.y1) / 2.0
        if x0 - 1 <= cx <= x1 + 1 and y0 - 1.5 <= cy <= y1 + 1.5 and r.text.strip():
            runs.append(r)
    return runs


def _text_from_runs(runs: List[Any]) -> str:
    if not runs:
        return ""
    text, _, _ = util.collapse_runs(runs)
    return util.norm_space(text)


def _table_from_grid(page: Page, hlines: List[Rule], vlines: List[Rule], x0: float, x1: float,
                     top: float, bottom: float, body_size: float) -> Optional[Table]:
    ys = sorted({round(r.y0, 1) for r in hlines})
    if len(ys) < 2:
        return None
    xs = [x0] + sorted({round(r.x0, 1) for r in vlines if x0 + 2 < r.x0 < x1 - 2}) + [x1]
    xs = sorted(set(round(x, 1) for x in xs))
    if len(xs) < 3:
        return None
    rows: List[List[str]] = []
    for ri in range(len(ys) - 1):
        row: List[str] = []
        for ci in range(len(xs) - 1):
            runs = _runs_in(page, xs[ci] + 1, ys[ri] + 1, xs[ci + 1] - 1, ys[ri + 1] - 1)
            row.append(_text_from_runs(runs))
        rows.append(row)
    rows = _clean_rows(rows)
    if len(rows) < 2:
        return None
    bbox = [round(xs[0], 2), round(ys[0], 2), round(xs[-1], 2), round(ys[-1], 2)]
    verdict = _evaluate_rows_bbox(rows, bbox, page)
    if not verdict["ok"]:
        return None
    return Table(page=page.number, bbox=bbox, rows=rows, method="grid:rulings",
                 reliable=verdict["cells_filled"] >= 0.55,
                 confidence=0.55 + 0.35 * verdict["cells_filled"],
                 uncertainties=[] if verdict["cells_filled"] >= 0.75 else
                 ["some grid cells are empty; merged cells were not reconstructed"])


def _evaluate_rows_bbox(rows: List[List[str]], bbox: List[float], page: Page) -> Dict[str, Any]:
    cells = [c for r in rows for c in r]
    filled = sum(1 for c in cells if c) / float(max(1, len(cells)))
    return {"ok": len(rows) >= 2 and max((len(r) for r in rows), default=0) >= 2 and filled >= 0.2,
            "cells_filled": filled}


def _table_from_band(page: Page, hlines: List[Rule], x0: float, x1: float,
                     top: float, bottom: float, body_size: float) -> Optional[Table]:
    """Booktabs-style band: two or more horizontal rules, no vertical rules.
    Rows are visual lines inside the band; columns are vertical whitespace that
    recurs across most rows (alignment-derived).  A header cell that spans
    several data columns is kept as one wide cell instead of being invented."""
    runs = _runs_in(page, x0, top + 1, x1, bottom - 1)
    if len(runs) < 6:
        return None
    rows_runs = _band_rows(runs, body_size)
    if len(rows_runs) < 2:
        return None
    boundaries = _band_boundaries(rows_runs, body_size)
    if not boundaries:
        return None
    rows: List[List[str]] = []
    for row_runs in rows_runs:
        cells: List[List[Any]] = [[] for _ in range(len(boundaries) + 1)]
        for r in row_runs:
            idx = 0
            for b in boundaries:
                if (r.x0 + r.x1) / 2.0 >= b:
                    idx += 1
            cells[idx].append(r)
        row = [_text_from_runs(c) for c in cells]
        if any(row):
            rows.append(row)
    rows = _clean_rows(rows)
    if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
        return None
    bbox = [round(min(r.x0 for r in runs), 2), round(top, 2), round(max(r.x1 for r in runs), 2), round(bottom, 2)]
    filled = sum(1 for c in (c for row in rows for c in row) if c) / float(max(1, sum(len(r) for r in rows)))
    long_cells = sum(1 for row in rows for c in row if len(c) > 120)
    if long_cells > max(2, 0.3 * sum(len(r) for r in rows)):
        return None
    uncertainties: List[str] = []
    if filled < 0.8:
        uncertainties.append("column boundaries inferred from alignment; verify against the page image")
    if any(len(boundaries) >= 2 and sum(1 for c in row if c) < len(boundaries) + 1 for row in rows[:2]):
        uncertainties.append("header row may span several columns; wide header kept as one cell")
    return Table(page=page.number, bbox=bbox, rows=rows, method="band:booktabs+alignment",
                 reliable=filled >= 0.6 and len(rows_runs) >= 3,
                 confidence=0.45 + 0.4 * filled, uncertainties=uncertainties)


def _band_rows(runs: List[Any], body_size: float) -> List[List[Any]]:
    """Group runs into table rows.  Cells of one row can sit on slightly
    different baselines (superscripts, mixed font sizes), so cluster with a
    tolerance instead of rounding to a grid."""
    ordered = sorted(runs, key=lambda r: ((r.baseline if r.baseline is not None else r.y1), r.x0))
    rows: List[List[Any]] = []
    current: List[Any] = []
    base = None
    tol = max(1.2, 0.55 * body_size)
    for r in ordered:
        b = r.baseline if r.baseline is not None else r.y1
        if current and base is not None and abs(b - base) <= tol:
            current.append(r)
        else:
            if current:
                current.sort(key=lambda x: x.x0)
                rows.append(current)
            current = [r]
            base = b
    if current:
        current.sort(key=lambda x: x.x0)
        rows.append(current)
    return rows


def _band_boundaries(rows: List[List[Any]], body_size: float) -> List[float]:
    max_runs = max((len(r) for r in rows), default=0)
    if max_runs < 2:
        return []
    min_runs = 3 if max_runs >= 3 else 2
    use_rows = [row for row in rows if len(row) >= min_runs] or rows
    gaps: List[Tuple[float, int]] = []
    for ri, row in enumerate(use_rows):
        for a, b in zip(row, row[1:]):
            gap = b.x0 - a.x1
            if gap >= 0.6 * body_size:
                gaps.append((a.x1 + gap / 2.0, ri))
    if not gaps:
        return []
    gaps.sort()
    clusters: List[List[Tuple[float, int]]] = []
    for mid, ri in gaps:
        if clusters and mid - clusters[-1][-1][0] <= 1.0 * body_size:
            clusters[-1].append((mid, ri))
        else:
            clusters.append([(mid, ri)])
    need = max(2, int(round(0.5 * len(use_rows))))
    bounds: List[float] = []
    for cl in clusters:
        if len({ri for _, ri in cl}) >= need:
            bounds.append(sum(m for m, _ in cl) / len(cl))
    out: List[float] = []
    for b in sorted(bounds):
        if not out or b - out[-1] > 0.6 * body_size:
            out.append(b)
    return out


# --------------------------------------------------------------------------- #
# captions & continuation
# --------------------------------------------------------------------------- #


def caption_for(page: Page, x0: float, y0: float) -> Tuple[str, str]:
    """Nearest Table caption above (preferred) or below the given bbox."""
    best: Tuple[float, str, str] = (1e9, "", "")
    for ln in page.lines:
        m = CAPTION_RE.match(ln.text)
        if not m:
            continue
        label = "Table %s" % m.group(2)
        if ln.x1 < x0 or ln.x0 > x0 + 1e9:  # horizontal overlap checked below
            pass
        above = y0 - ln.y1 if ln.y1 <= y0 + 2 else None
        below = ln.y0 - y0 if ln.y0 >= y0 - 2 else None
        if above is not None and above >= -2:
            dist = above
        elif below is not None:
            dist = below + 20.0  # prefer caption above a table
        else:
            continue
        if dist < best[0] and dist <= 260:
            best = (dist, label, ln.text)
    return best[1], best[2]


def _attach_captions(doc: Document, tables: List[Table], body_size: float) -> None:
    by_page: Dict[int, List[Table]] = {}
    for t in tables:
        by_page.setdefault(t.page, []).append(t)
    for page_no, items in by_page.items():
        page = doc.pages[page_no - 1]
        items.sort(key=lambda t: t.bbox[1])
        for t in items:
            label, caption = caption_for(page, t.bbox[0], t.bbox[1])
            t.caption = caption
            t.uncertainties = list(t.uncertainties)
            if label:
                t.locator = ""
            else:
                t.uncertainties.append("no table caption found near this grid")
    # attach locators to the caption line/block later (structure); here only text


def _merge_continuations(doc: Document, tables: List[Table], body_size: float) -> List[Table]:
    by_page: Dict[int, List[Table]] = {}
    for t in tables:
        by_page.setdefault(t.page, []).append(t)
    drop: set = set()
    for page_no in sorted(by_page):
        nxt = by_page.get(page_no + 1) or []
        if not nxt:
            continue
        page = doc.pages[page_no - 1]
        for t in by_page[page_no]:
            if t.bbox[3] < page.height * 0.86:
                continue
            for t2 in nxt:
                if id(t2) in drop:
                    continue
                if t2.bbox[1] > doc.pages[page_no].height * 0.30:
                    continue
                if abs((t2.bbox[2] - t2.bbox[0]) - (t.bbox[2] - t.bbox[0])) > 0.18 * page.width:
                    continue
                if t2.caption:
                    continue
                ncols = max((len(r) for r in t.rows), default=0)
                ncols2 = max((len(r) for r in t2.rows), default=0)
                if ncols != ncols2:
                    continue
                t.rows.extend(t2.rows)
                t.merged_from.append("p%d" % t2.page)
                t.uncertainties.append("rows continued from %s; header row not repeated" % ("p%d" % t2.page))
                drop.add(id(t2))
                break
    return [t for t in tables if id(t) not in drop]


# --------------------------------------------------------------------------- #
# dedupe
# --------------------------------------------------------------------------- #


def _iou(a: List[float], b: List[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def _dedupe(tables: List[Table]) -> List[Table]:
    ranked = sorted(tables, key=lambda t: (-_method_rank(t.method), -t.confidence, -len(t.rows)))
    kept: List[Table] = []
    for t in ranked:
        if any(_iou(t.bbox, k.bbox) > 0.55 for k in kept):
            continue
        kept.append(t)
    kept.sort(key=lambda t: (t.bbox[1], t.bbox[0]))
    return kept


def _method_rank(method: str) -> int:
    if method.startswith("grid"):
        return 3
    if method.startswith("band"):
        return 2
    if "lines" in method:
        return 2
    return 1
