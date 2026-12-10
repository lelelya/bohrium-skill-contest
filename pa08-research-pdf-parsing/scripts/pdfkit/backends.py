# -*- coding: utf-8 -*-
"""Backend adapters: every backend fills the same `model.Page` shape.

Order of preference: PyMuPDF (fast, block/line structure, table candidates) ->
pdfplumber (word coordinates, table candidates) -> pypdf (text + baseline only)
-> minipdf (bundled, standard library only).  A backend that raises at import,
open or parse time is skipped and its failure is recorded; the caller always
gets an honest `Document` with `backend` = "" when nothing worked.
"""
from __future__ import annotations

import os
import traceback
from typing import Any, Dict, List, Optional

from .model import Document, Image, Page, Rule, Run

_IMPORT_CACHE: Dict[str, Dict[str, Any]] = {}


def _note(store: Dict[str, Any], key: str, value: Any) -> None:
    store.setdefault(key, value)


def probe() -> Dict[str, Any]:
    """Report which backends can be imported, without opening any file."""
    out: Dict[str, Any] = {"python": _python_version(), "backends": {}}
    for name in ("pymupdf", "pdfplumber", "pypdf", "minipdf"):
        info = {"available": False, "version": "", "error": ""}
        try:
            if name == "pymupdf":
                import fitz  # type: ignore

                info.update(available=True, version=getattr(fitz, "__version__", getattr(fitz, "VersionBind", "")))
            elif name == "pdfplumber":
                import pdfplumber  # type: ignore

                info.update(available=True, version=getattr(pdfplumber, "__version__", ""))
            elif name == "pypdf":
                import pypdf  # type: ignore

                info.update(available=True, version=getattr(pypdf, "__version__", ""))
            elif name == "minipdf":
                from . import minipdf  # noqa: F401

                info.update(available=True, version=getattr(minipdf, "VERSION", "1"))
        except Exception as exc:  # noqa: BLE001 - any import failure means "not usable"
            info["error"] = "%s: %s" % (type(exc).__name__, exc)
        out["backends"][name] = info
    return out


def _python_version() -> str:
    import platform

    return "Python %s (%s)" % (platform.python_version(), platform.system())


def open_document(
    path: str,
    backend: str = "auto",
    max_pages: Optional[int] = None,
    allow_minipdf: bool = True,
) -> Document:
    """Parse one PDF file, falling back across backends.

    A backend is accepted when it opens the file and yields at least one
    character of text, or when the file genuinely has no text layer (in which
    case the first backend that opens it is kept and the pages are marked
    textless).  When every backend fails the returned Document has `error`.
    """
    doc = Document(path=path)
    try:
        doc.size_bytes = os.path.getsize(path)
    except OSError as exc:
        doc.error = "cannot stat file: %s" % exc
        return doc

    if backend != "auto":
        chain = [backend]
    else:
        chain = ["pymupdf", "pdfplumber", "pypdf"]
        if allow_minipdf:
            chain.append("minipdf")

    attempts: List[Dict[str, Any]] = []
    for name in chain:
        try:
            candidate = _parse_with(name, path, max_pages)
        except Exception as exc:  # noqa: BLE001
            attempts.append({"backend": name, "ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                             "trace": traceback.format_exc(limit=2)})
            continue
        chars = sum(p.text_chars() for p in candidate.pages)
        candidate.probe = {"attempts": attempts, "chosen": name, "chars": chars}
        attempts.append({"backend": name, "ok": True, "chars": chars, "pages": candidate.n_pages})
        if chars > 0 or candidate.encrypted or not candidate.pages:
            doc = candidate
            doc.probe = {"attempts": attempts, "chosen": name, "chars": chars}
            break
        # opened but produced no text at all: another backend may do better
        attempts[-1]["empty"] = True
        if doc.pages == []:
            doc = candidate
        if candidate.pages and all(p.native_lines or p.runs for p in candidate.pages):
            continue
    else:
        if doc.pages == [] and attempts:
            doc.error = "all backends failed: " + "; ".join(
                "%s: %s" % (a["backend"], a.get("error", "empty")) for a in attempts
            )
            doc.probe = {"attempts": attempts, "chosen": ""}
    if not doc.probe:
        doc.probe = {"attempts": attempts, "chosen": doc.backend, "chars": sum(p.text_chars() for p in doc.pages)}
    return doc


# --------------------------------------------------------------------------- #
# PyMuPDF
# --------------------------------------------------------------------------- #


def _parse_with(name: str, path: str, max_pages: Optional[int]) -> Document:
    if name == "pymupdf":
        return _parse_pymupdf(path, max_pages)
    if name == "pdfplumber":
        return _parse_pdfplumber(path, max_pages)
    if name == "pypdf":
        return _parse_pypdf(path, max_pages)
    if name == "minipdf":
        return _parse_minipdf(path, max_pages)
    raise ValueError("unknown backend %r" % (name,))


def _parse_pymupdf(path: str, max_pages: Optional[int]) -> Document:
    import fitz  # type: ignore

    doc = Document(backend="pymupdf", backend_version=getattr(fitz, "__version__", getattr(fitz, "VersionBind", "")))
    fdoc = fitz.open(path)
    try:
        if fdoc.needs_pass:
            doc.encrypted = True
            if not fdoc.authenticate(""):
                doc.error = "encrypted PDF: password required"
                doc.n_pages = 0
                return doc
        doc.metadata = {k: v for k, v in (fdoc.metadata or {}).items() if v}
        n = fdoc.page_count
        if max_pages:
            n = min(n, max_pages)
        doc.n_pages = n
        for idx in range(n):
            fp = fdoc[idx]
            page = Page(number=idx + 1, width=float(fp.rect.width), height=float(fp.rect.height),
                        rotation=int(fp.rotation or 0))
            try:
                _pymupdf_text(fp, page)
            except Exception as exc:  # noqa: BLE001
                page.warnings.append("text extraction failed: %s: %s" % (type(exc).__name__, exc))
            try:
                _pymupdf_rules(fp, page)
            except Exception as exc:  # noqa: BLE001
                page.warnings.append("drawing extraction failed: %s" % exc)
            try:
                info = fp.get_image_info()
                for im in info:
                    b = im.get("bbox")
                    if b:
                        page.images.append(Image(b[0], b[1], b[2], b[3], str(im.get("xref", ""))))
            except Exception as exc:  # noqa: BLE001
                page.warnings.append("image extraction failed: %s" % exc)
            try:
                page.layouts["table_candidates"] = _pymupdf_table_candidates(fp)
            except Exception as exc:  # noqa: BLE001
                page.layouts["table_candidates"] = []
                page.warnings.append("table detection failed: %s: %s" % (type(exc).__name__, exc))
            doc.pages.append(page)
    finally:
        try:
            fdoc.close()
        except Exception:
            pass
    return doc


def _pymupdf_text(fp: Any, page: Page) -> None:
    data = fp.get_text("dict")
    block_no = 0
    for block in data.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        block_no += 1
        for line in block.get("lines", []):
            runs: List[Run] = []
            for span in line.get("spans", []):
                text = span.get("text") or ""
                if not text.strip():
                    continue
                b = span.get("bbox") or (0, 0, 0, 0)
                f = int(span.get("flags") or 0)
                flags = 0
                if f & 16:
                    flags |= 1
                if f & 2:
                    flags |= 2
                if f & 8:
                    flags |= 4
                if f & 1:
                    flags |= 8
                origin = span.get("origin") or (b[0], b[3])
                runs.append(
                    Run(
                        text=text,
                        x0=float(b[0]), y0=float(b[1]), x1=float(b[2]), y1=float(b[3]),
                        size=float(span.get("size") or 10.0),
                        font=str(span.get("font") or ""),
                        baseline=float(origin[1]) if len(origin) > 1 else None,
                        flags=flags,
                        seq=len(page.runs),
                        dir=tuple(line.get("dir") or (1.0, 0.0)),
                    )
                )
                page.runs.append(runs[-1])
            if runs:
                for run in runs:
                    run.native_block = block_no
                page.native_lines.append(runs)


def _pymupdf_rules(fp: Any, page: Page) -> None:
    for d in fp.get_drawings():
        width = float(d.get("width") or 0.0)
        for item in d.get("items", []):
            kind = item[0]
            if kind == "l":
                p1, p2 = item[1], item[2]
                dx = abs(p2.x - p1.x)
                dy = abs(p2.y - p1.y)
                if dy <= 1.0 and dx >= 4:
                    page.rules.append(Rule(min(p1.x, p2.x), (p1.y + p2.y) / 2.0, max(p1.x, p2.x),
                                           (p1.y + p2.y) / 2.0, max(width, 0.3)))
                elif dx <= 1.0 and dy >= 4:
                    page.rules.append(Rule((p1.x + p2.x) / 2.0, min(p1.y, p2.y), (p1.x + p2.x) / 2.0,
                                           max(p1.y, p2.y), max(width, 0.3)))
            elif kind == "re":
                r = item[1]
                w, h = float(r.width), float(r.height)
                if h <= 2.0 and w >= 8:
                    page.rules.append(Rule(float(r.x0), float((r.y0 + r.y1) / 2.0), float(r.x1),
                                           float((r.y0 + r.y1) / 2.0), max(h, 0.3)))
                elif w <= 2.0 and h >= 8:
                    page.rules.append(Rule(float((r.x0 + r.x1) / 2.0), float(r.y0),
                                           float((r.x0 + r.x1) / 2.0), float(r.y1), max(w, 0.3)))


def _pymupdf_table_candidates(fp: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    find = getattr(fp, "find_tables", None)
    if find is None:
        return out
    for strategy in ("lines", "text"):
        try:
            found = find(strategy=strategy)
        except Exception:
            try:
                found = find(vertical_strategy=strategy, horizontal_strategy=strategy)
            except Exception:
                continue
        try:
            tables = list(found.tables)
        except Exception:
            continue
        for t in tables:
            try:
                rows = [[("" if c is None else str(c)) for c in row] for row in t.extract()]
            except Exception:
                rows = []
            out.append({"strategy": strategy, "bbox": [float(v) for v in t.bbox], "rows": rows})
    return out


# --------------------------------------------------------------------------- #
# pdfplumber
# --------------------------------------------------------------------------- #


def _parse_pdfplumber(path: str, max_pages: Optional[int]) -> Document:
    import pdfplumber  # type: ignore

    doc = Document(backend="pdfplumber", backend_version=getattr(pdfplumber, "__version__", ""))
    with pdfplumber.open(path) as pdf:
        doc.metadata = dict(pdf.metadata or {})
        n = len(pdf.pages)
        if max_pages:
            n = min(n, max_pages)
        doc.n_pages = n
        for idx in range(n):
            p = pdf.pages[idx]
            page = Page(number=idx + 1, width=float(p.width), height=float(p.height),
                        rotation=int(getattr(p, "rotation", 0) or 0))
            try:
                words = p.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False)
            except Exception as exc:  # noqa: BLE001
                words = []
                page.warnings.append("word extraction failed: %s" % exc)
            for w in words:
                text = w.get("text") or ""
                if not text.strip():
                    continue
                run = Run(
                    text=text, x0=float(w["x0"]), y0=float(w["top"]), x1=float(w["x1"]), y1=float(w["bottom"]),
                    size=float(w.get("size") or 10.0), font=str(w.get("fontname") or ""),
                    baseline=float(w.get("bottom") or 0.0) - 0.22 * float(w.get("size") or 10.0),
                    seq=len(page.runs),
                )
                page.runs.append(run)
            try:
                for ln in p.lines:
                    x0, x1 = float(ln["x0"]), float(ln["x1"])
                    y0, y1 = float(ln["top"]), float(ln["bottom"])
                    if abs(y1 - y0) <= 1.2 and abs(x1 - x0) >= 4:
                        page.rules.append(Rule(min(x0, x1), (y0 + y1) / 2, max(x0, x1), (y0 + y1) / 2, 0.6))
                    elif abs(x1 - x0) <= 1.2 and abs(y1 - y0) >= 4:
                        page.rules.append(Rule((x0 + x1) / 2, min(y0, y1), (x0 + x1) / 2, max(y0, y1), 0.6))
                for rc in p.rects:
                    w, h = float(rc["x1"]) - float(rc["x0"]), float(rc["bottom"]) - float(rc["top"])
                    if h <= 2 and w >= 8:
                        page.rules.append(Rule(float(rc["x0"]), (float(rc["top"]) + float(rc["bottom"])) / 2,
                                               float(rc["x1"]), (float(rc["top"]) + float(rc["bottom"])) / 2, h))
                    elif w <= 2 and h >= 8:
                        page.rules.append(Rule((float(rc["x0"]) + float(rc["x1"])) / 2, float(rc["top"]),
                                               (float(rc["x0"]) + float(rc["x1"])) / 2, float(rc["bottom"]), w))
            except Exception as exc:  # noqa: BLE001
                page.warnings.append("rule extraction failed: %s" % exc)
            try:
                for im in p.images:
                    page.images.append(Image(float(im["x0"]), float(im["top"]), float(im["x1"]),
                                             float(im["bottom"]), str(im.get("name", ""))))
            except Exception as exc:  # noqa: BLE001
                page.warnings.append("image extraction failed: %s" % exc)
            try:
                page.layouts["table_candidates"] = _pdfplumber_table_candidates(p)
            except Exception as exc:  # noqa: BLE001
                page.layouts["table_candidates"] = []
                page.warnings.append("table detection failed: %s: %s" % (type(exc).__name__, exc))
            doc.pages.append(page)
    return doc


def _pdfplumber_table_candidates(p: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    settings = {
        "lines": {"vertical_strategy": "lines", "horizontal_strategy": "lines"},
        "text": {"vertical_strategy": "text", "horizontal_strategy": "text"},
    }
    for name, st in settings.items():
        try:
            tables = p.find_tables(table_settings=st)
        except Exception:
            continue
        for t in tables:
            try:
                rows = [[("" if c is None else str(c)) for c in row] for row in t.extract()]
            except Exception:
                rows = []
            out.append({"strategy": name, "bbox": [float(v) for v in t.bbox], "rows": rows})
    return out


# --------------------------------------------------------------------------- #
# pypdf (text-only fallback with baselines)
# --------------------------------------------------------------------------- #


def _parse_pypdf(path: str, max_pages: Optional[int]) -> Document:
    from pypdf import PdfReader  # type: ignore

    doc = Document(backend="pypdf", backend_version=getattr(__import__("pypdf"), "__version__", ""))
    reader = PdfReader(path)
    if reader.is_encrypted:
        doc.encrypted = True
        try:
            reader.decrypt("")
        except Exception:
            doc.error = "encrypted PDF: password required"
            return doc
    doc.metadata = dict(reader.metadata or {})
    n = len(reader.pages)
    if max_pages:
        n = min(n, max_pages)
    doc.n_pages = n
    for idx in range(n):
        rp = reader.pages[idx]
        box = rp.mediabox
        w, h = float(box.width), float(box.height)
        page = Page(number=idx + 1, width=w, height=h)

        def visitor(text: str, cm: Any, tm: Any, font_dict: Any, font_size: Any) -> None:
            if not text or not text.strip():
                return
            try:
                x = float(tm[4]) if not cm else float(cm[0] * tm[4] + cm[2] * tm[5] + cm[4])
                y = float(tm[5]) if not cm else float(cm[1] * tm[4] + cm[3] * tm[5] + cm[5])
            except Exception:
                x, y = 0.0, h
            size = float(font_size or 10.0)
            run = Run(text=text, x0=x, y0=h - y - size, x1=x + max(1.0, size * 0.5 * len(text)),
                      y1=h - y + size * 0.2, size=size, font=str((font_dict or {}).get("/BaseFont", "")),
                      baseline=h - y, seq=len(page.runs))
            page.runs.append(run)

        try:
            rp.extract_text(visitor_text=visitor)
        except Exception as exc:  # noqa: BLE001
            page.warnings.append("text extraction failed: %s" % exc)
        if page.runs:
            page.native_lines = []
        doc.pages.append(page)
    return doc


# --------------------------------------------------------------------------- #
# minipdf
# --------------------------------------------------------------------------- #


def _parse_minipdf(path: str, max_pages: Optional[int]) -> Document:
    from . import minipdf  # local import: keeps start-up cheap and errors local

    return minipdf.parse_document(path, max_pages=max_pages)
