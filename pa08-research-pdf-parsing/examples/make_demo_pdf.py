#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_demo_pdf.py — generate a tiny SYNTHETIC paper used as the minimal example.

It is a plain-text-only PDF writer (standard library).  The generated document
is deliberately synthetic and is never a formal evaluation case.  It exercises,
on two pages:

  * a repeated header and page-number footer     (must not leak into body text)
  * a full-width title/abstract, then two columns (reading order left -> right)
  * a booktabs 5x3 table with 3 rules and no vertical lines
  * a numbered display equation with a superscript
  * a vector figure with a caption
  * a short reference list

Usage:
    python make_demo_pdf.py --out demo.pdf [--expected demo_expected.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Sequence, Tuple

PAGE_W, PAGE_H = 612.0, 792.0

# Helvetica widths (1/1000 em) for ASCII 32..126 — keeps the generated PDF
# faithful to what a real text layer looks like.
HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
        556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
        1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
        667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
        333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
        556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]


def esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text(x: float, y_top: float, size: float, s: str, font: str = "F1") -> str:
    return "BT /%s %.2f Tf 1 0 0 1 %.2f %.2f Tm (%s) Tj ET\n" % (
        font, size, x, PAGE_H - y_top, esc(s))


def centered(s: str, size: float, y_top: float, width: float = PAGE_W, font: str = "F1") -> str:
    w = sum(HELV[ord(ch) - 32] for ch in s if 32 <= ord(ch) <= 126) / 1000.0 * size
    return text((width - w) / 2.0, y_top, size, s, font)


def rule(x0: float, y_top: float, x1: float, width: float = 0.8) -> str:
    y = PAGE_H - y_top
    return "%.2f w %.2f %.2f m %.2f %.2f l S\n" % (width, x0, y, x1, y)


def rect(x0: float, y_top: float, x1: float, y1_top: float) -> str:
    return "0.8 w %.2f %.2f %.2f %.2f re S\n" % (x0, PAGE_H - y1_top, x1 - x0, y1_top - y_top)


def para(x: float, y_top: float, width: float, lines: Sequence[str], size: float = 10.0,
         leading: float = 12.0) -> Tuple[str, float]:
    out = []
    y = y_top
    for line in lines:
        out.append(text(x, y, size, line))
        y += leading
    return "".join(out), y


def build_pdf() -> Tuple[bytes, Dict[str, object]]:
    p1: List[str] = []
    p2: List[str] = []
    p1.append(text(72, 36, 8, "Demo Header - synthetic paper", "F1"))
    p1.append(text(300, 760, 8, "1"))
    p1.append(centered("A Synthetic Demo Paper for PDF Parsing", 17, 92, font="F2"))
    p1.append(centered("Ada Example and Bob Sample", 11, 116))
    p1.append(text(72, 150, 12, "Abstract", "F2"))
    abstract = [
        "This synthetic paper exists only to demonstrate the parsing skill. It contains a",
        "repeated header, two columns, a booktabs table, a numbered equation, a figure and",
        "a short reference list. Every sentence is authored for this demo and is not a",
        "formal evaluation case.",
    ]
    body, _ = para(72, 170, 468, abstract)
    p1.append(body)
    p1.append(text(72, 238, 12, "1 Introduction", "F2"))
    left = ["The parser must recover the reading order", "of a two-column page without mixing",
            "the left and right columns into a single", "interleaved stream of lines."]
    right = ["It must also separate the running header", "and the page-number footer from the",
             "body text, and keep every paragraph", "locatable by page and block."]
    body, _ = para(72, 262, 218, left)
    p1.append(body)
    body, _ = para(306, 262, 218, right)
    p1.append(body)

    p2.append(text(72, 36, 8, "Demo Header - synthetic paper", "F1"))
    p2.append(text(300, 760, 8, "2"))
    p2.append(text(72, 70, 12, "2 Results", "F2"))
    p2.append(text(72, 94, 9.5, "Table 1: Demo results for three models."))
    rows = [["Model", "Accuracy", "F1"],
            ["Alpha", "91.2", "88.5"],
            ["Beta", "89.7", "86.1"],
            ["Gamma", "87.3", "84.9"],
            ["Delta", "85.0", "82.2"]]
    col_x = [80.0, 230.0, 340.0]
    y = 112.0
    p2.append(rule(72, 106, 430))
    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            p2.append(text(col_x[ci], y, 9.5, cell, "F2" if ri == 0 else "F1"))
        y += 15.0
        if ri == 0:
            p2.append(rule(72, y - 3, 430))
    p2.append(rule(72, y - 3, 430))
    p2.append(text(72, 235, 12, "3 Discussion", "F2"))
    body, _ = para(72, 258, 468, [
        "The minimum example can be executed offline with the Python standard library.",
        "If a third-party PDF library exists it is used first; otherwise the bundled",
        "parser reads the text layer directly.",
    ])
    p2.append(body)
    eq = centered("E = mc", 11, 340)
    # superscript 2 positioned after the centred equation
    x_eq = (PAGE_W - (sum(HELV[ord(c) - 32] for c in "E = mc") / 1000.0 * 11)) / 2.0
    eq += text(x_eq + 35.0, 336.0, 7.0, "2")
    eq += text(500.0, 340.0, 11.0, "(1)")
    p2.append(eq)
    p2.append(rect(72, 390, 200, 450))
    p2.append(text(72, 466, 9.5, "Figure 1: A synthetic vector diagram."))
    p2.append(text(72, 510, 12, "References", "F2"))
    p2.append(text(72, 532, 9.0, "[1] A. Example. A demo reference. Demo Press, 2024."))
    p2.append(text(72, 546, 9.0, "[2] B. Sample. Another demo reference. Demo Press, 2025."))

    fonts = [
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding "
        b"/FirstChar 32 /LastChar 126 /Widths [" + b" ".join(str(w).encode() for w in HELV) + b"] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding "
        b"/FirstChar 32 /LastChar 126 /Widths [" + b" ".join(str(w).encode() for w in HELV) + b"] >>",
    ]
    return assemble([("".join(p1)).encode("latin-1"), ("".join(p2)).encode("latin-1")], fonts), {
        "pages": 2,
        "table": {"caption": "Table 1: Demo results for three models.", "rows": rows},
        "columns": {"page": 1, "left_x": 72.0, "right_x": 306.0},
        "header": "Demo Header - synthetic paper",
        "footer_pages": [1, 2],
        "equation": {"text": "E = mc^2", "number": "1"},
        "references": 2,
    }


def assemble(page_contents: List[bytes], fonts: List[bytes]) -> bytes:
    objects: List[bytes] = []

    def add(data: bytes) -> int:
        objects.append(data)
        return len(objects)

    catalog = add(b"<< /Type /Catalog /Pages 2 0 R >>")
    pages_num = add(b"")  # placeholder
    font_nums = [add(f) for f in fonts]
    page_nums = []
    for content in page_contents:
        stream = b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream"
        cnum = add(stream)
        page = add(("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] "
                    "/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> /Contents %d 0 R >>"
                    % (pages_num, font_nums[0], font_nums[1], cnum)).encode())
        page_nums.append(page)
    kids = b" ".join(("%d 0 R" % n).encode() for n in page_nums)
    objects[pages_num - 1] = b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(page_nums)).encode() + b" >>"
    info = add(b"<< /Title (A Synthetic Demo Paper for PDF Parsing) "
               b"/Author (Ada Example; Bob Sample) /Producer (pdflit demo generator) >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(("%d 0 obj\n" % i).encode() + obj + b"\nendobj\n")
    xref = len(out)
    out.extend(b"xref\n0 " + str(len(objects) + 1).encode() + b"\n")
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(("%010d 00000 n \n" % off).encode())
    out.extend(b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R /Info "
               + str(info).encode() + b" 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out)


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the synthetic demo PDF.")
    parser.add_argument("--out", default="demo.pdf")
    parser.add_argument("--expected", default="")
    args = parser.parse_args(argv)
    pdf, expected = build_pdf()
    with open(args.out, "wb") as fh:
        fh.write(pdf)
    if args.expected:
        with open(args.expected, "w", encoding="utf-8") as fh:
            json.dump(expected, fh, ensure_ascii=False, indent=2)
    print("wrote %s (%d bytes, synthetic)" % (args.out, len(pdf)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
