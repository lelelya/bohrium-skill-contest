# -*- coding: utf-8 -*-
"""pdflit data model.

Coordinate system: page space, origin at the top-left corner, y grows downward,
units are PDF points (1/72 inch), exactly like PyMuPDF's page coordinates.
Every producer (backend) must normalise into this system.

A page carries low-level `runs` (text spans with bboxes), `rules` (thin filled
rectangles / stroked lines, used for table grids) and `images` (raster image
bboxes).  Layout turns them into `lines`, `blocks`, `tables`, `figures`.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple


def _r(v: float, nd: int = 2) -> float:
    try:
        return round(float(v), nd)
    except Exception:
        return 0.0


@dataclass
class Run:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float = 10.0
    font: str = ""
    baseline: Optional[float] = None
    flags: int = 0            # 1 bold, 2 italic, 4 monospaced, 8 superscript, 16 subscript
    seq: int = 0              # content-stream order
    dir: Tuple[float, float] = (1.0, 0.0)
    native_block: int = -1

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "t": self.text,
            "x0": _r(self.x0), "y0": _r(self.y0), "x1": _r(self.x1), "y1": _r(self.y1),
            "size": _r(self.size), "font": self.font, "flags": self.flags,
        }


@dataclass
class Rule:
    """A horizontal or vertical rule; w/h are its thickness."""
    x0: float
    y0: float
    x1: float
    y1: float
    width: float = 0.5

    @property
    def horizontal(self) -> bool:
        return (self.x1 - self.x0) >= (self.y1 - self.y0)

    def to_dict(self) -> Dict[str, Any]:
        return {"x0": _r(self.x0), "y0": _r(self.y0), "x1": _r(self.x1), "y1": _r(self.y1), "w": _r(self.width)}


@dataclass
class Image:
    x0: float
    y0: float
    x1: float
    y1: float
    name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"x0": _r(self.x0), "y0": _r(self.y0), "x1": _r(self.x1), "y1": _r(self.y1), "name": self.name}


@dataclass
class Page:
    number: int
    width: float
    height: float
    runs: List[Run] = field(default_factory=list)
    rules: List[Rule] = field(default_factory=list)
    images: List[Image] = field(default_factory=list)
    rotation: int = 0
    # set by a backend that can already group runs into visual lines (PyMuPDF)
    native_lines: List[List[Run]] = field(default_factory=list)
    # populated by layout
    lines: List["Line"] = field(default_factory=list)
    layouts: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)

    def text_chars(self) -> int:
        return sum(len(r.text) for r in self.runs)


@dataclass
class Line:
    page: int
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    baseline: float
    runs: List[Run] = field(default_factory=list)
    column: int = 0
    kind: str = "body"
    block: int = 0
    seq: int = 0
    bold: bool = False
    dir: Tuple[float, float] = (1.0, 0.0)
    native_block: int = -1
    read_order: int = -1

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text, "x0": _r(self.x0), "y0": _r(self.y0),
            "x1": _r(self.x1), "y1": _r(self.y1), "size": _r(self.size),
            "column": self.column, "kind": self.kind, "block": self.block,
        }


@dataclass
class Block:
    """One locatable unit in reading order (paragraph / heading / table / figure
    caption / equation / reference entry / footnote / header / footer)."""
    page: int
    id: int                      # 1-based, per page, in reading order
    kind: str
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    column: int = 0
    lines: List[Line] = field(default_factory=list)
    section: str = ""            # section path, e.g. "3.2 Training"
    level: int = 0
    order: int = 0               # internal reading-order key (line sequence)
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def locator(self) -> str:
        return "p%d:b%d" % (self.page, self.id)

    @property
    def bbox(self) -> List[float]:
        return [_r(self.x0), _r(self.y0), _r(self.x1), _r(self.y1)]

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "locator": self.locator,
            "page": self.page,
            "block": self.id,
            "kind": self.kind,
            "text": self.text,
            "bbox": self.bbox,
            "column": self.column,
        }
        if self.section:
            d["section"] = self.section
        if self.level:
            d["level"] = self.level
        if self.extra:
            d["extra"] = self.extra
        return d


@dataclass
class Table:
    page: int
    bbox: List[float]
    rows: List[List[str]] = field(default_factory=list)
    caption: str = ""
    locator: str = ""
    reliable: bool = True
    method: str = ""
    confidence: float = 0.0
    n_rows: int = 0
    n_cols: int = 0
    uncertainties: List[str] = field(default_factory=list)
    merged_from: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "caption": self.caption,
            "locator": self.locator,
            "page": self.page,
            "bbox": self.bbox,
            "rows": self.rows,
            "n_rows": len(self.rows) or self.n_rows,
            "n_cols": (max((len(r) for r in self.rows), default=0)) or self.n_cols,
            "reliable": self.reliable,
            "method": self.method,
            "confidence": _r(self.confidence, 3),
            "uncertainties": self.uncertainties,
            "merged_from": self.merged_from,
        }


@dataclass
class Figure:
    page: int
    bbox: List[float]
    caption: str = ""
    label: str = ""
    locator: str = ""
    kind: str = "raster"          # raster | vector | caption-only
    uncertainties: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "caption": self.caption,
            "locator": self.locator,
            "page": self.page,
            "bbox": self.bbox,
            "kind": self.kind,
            "uncertainties": self.uncertainties,
        }


@dataclass
class Equation:
    page: int
    locator: str
    text: str
    number: str = ""
    method: str = ""
    uncertainties: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "locator": self.locator,
            "page": self.page,
            "number": self.number,
            "text": self.text,
            "method": self.method,
            "uncertainties": self.uncertainties,
        }


@dataclass
class Cell:
    row: int
    col: int
    text: str
    row_span: int = 1
    col_span: int = 1

    def to_dict(self) -> Dict[str, Any]:
        d = {"r": self.row, "c": self.col, "text": self.text}
        if self.row_span > 1:
            d["row_span"] = self.row_span
        if self.col_span > 1:
            d["col_span"] = self.col_span
        return d


@dataclass
class Document:
    path: str = ""
    sha256: str = ""
    size_bytes: int = 0
    n_pages: int = 0
    backend: str = ""
    backend_version: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    pages: List[Page] = field(default_factory=list)
    blocked_signature: bool = False
    encrypted: bool = False
    error: str = ""
    warnings: List[str] = field(default_factory=list)
    probe: Dict[str, Any] = field(default_factory=dict)


def dataclass_dict(obj: Any) -> Dict[str, Any]:
    return asdict(obj)
