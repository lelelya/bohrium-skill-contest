# -*- coding: utf-8 -*-
"""pdfmini — vendored, standard-library PDF text extractor (the guaranteed fallback).

`minipdf.py` and `model.py` are copied unchanged from the pa06 `noteskit` package
(verified there on real PDFs under `python -S`).  Nothing outside the Python standard
library is imported, so this backend keeps working on an image that ships none of
PyMuPDF / pdfplumber / pypdf / pdftotext.

Only the package wrapper lives here; the parser is untouched, which keeps the
provenance obvious: if a parsing bug is found, fix it upstream and re-copy.
"""
from __future__ import annotations

import sys as _sys

# the vendored parser is imported at most once per run; never leave __pycache__ inside the
# submitted package (the platform counts every file in it)
_sys.dont_write_bytecode = True

from .minipdf import PDFError, EncryptedPDF, VERSION, parse_document  # noqa: F401,E402
from .model import Document, Image, Page, Rule, Run  # noqa: F401,E402

__all__ = ["parse_document", "PDFError", "EncryptedPDF", "VERSION", "Document", "Page",
           "Run", "Rule", "Image"]
