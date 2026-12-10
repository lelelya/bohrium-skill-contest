# -*- coding: utf-8 -*-
"""pdflit — a deterministic PDF reading/structure toolkit (standard library only).

Public entry points live next to this package (parse_pdf.py, make_result.py,
validate_result.py, query.py); this package only provides the engine:

    backends.open_document(path)  -> model.Document (multi-backend, honest fallback)
    layout.analyze(doc)           -> body size, columns, reading order, margin classes
    structure.build(doc, info)    -> blocks / sections / metadata / references / equations
    tables.detect(doc, info)      -> validated tables, cross-page continuations
"""
from __future__ import annotations

__version__ = "1.0.0"
