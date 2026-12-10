# -*- coding: utf-8 -*-
"""Small helpers shared by every pdflit module (standard library only)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

LOCATOR_RE = re.compile(r"^p(?P<page>\d+):b(?P<block>\d+)(?::c(?P<start>\d+)-(?P<end>\d+))?$")

# Ligatures and typographic variants that PDF text layers often keep.  Expanding
# them changes the character stream, so callers must decide: `display_norm`
# (keeps the original) vs `match_norm` (expands, for substring verification).
LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
    "\u00a0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ", "\u200a": " ",
    "\u200b": "", "\u00ad": "",
}

SOFT_HYPHEN = "\u00ad"
MATH_HINTS = set("=+-×÷≤≥≠≈∑∏∫√∂∇∞∈∉⊂⊃∪∩→←↔⇒⇔±∓·⋅∘⊗⊕αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path: str, data: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def write_text(path: str, text: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def norm_space(text: str) -> str:
    """Collapse whitespace, drop soft hyphens, expand typographic ligatures.

    Ligature expansion is a standard text-layer normalisation (fi/fl/ff...), not
    a content change: it makes the same word comparable across PDF producers
    that either keep U+FB01 or emit "fi" directly.
    """
    if not text:
        return ""
    for src, dst in LIGATURES.items():
        if src in text:
            text = text.replace(src, dst)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def display_norm(text: str) -> str:
    """Text meant for reading: keep ligatures/symbols, normalise spaces."""
    return norm_space(text)


def match_norm(text: str) -> str:
    """Aggressive normalisation used only to verify quotes against the source."""
    if not text:
        return ""
    out = []
    for ch in text:
        out.append(LIGATURES.get(ch, ch))
    text = "".join(out)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u2212", "-").replace("\u2010", "-").replace("\u2011", "-")
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"-\s*\n\s*(?=[a-z])", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def collapse_runs(runs: Iterable[Any], gap_factor: float = 0.16) -> Tuple[str, float, float]:
    """Join runs on one visual line left-to-right, inserting a space when the
    horizontal gap is wider than `gap_factor * font_size`."""
    items = sorted([r for r in runs if getattr(r, "text", "")], key=lambda r: (r.x0, r.seq))
    parts: List[str] = []
    prev = None
    for r in items:
        if prev is not None:
            gap = r.x0 - prev.x1
            size = max(6.0, min(prev.size or 10.0, r.size or 10.0))
            if gap > gap_factor * size and not parts[-1].endswith((" ", "-", "\u2013")):
                parts.append(" ")
            elif gap < -0.5 * size and parts and not parts[-1].endswith(" "):
                # overlapping runs: keep a space only if the text would merge words
                if parts[-1][-1:].isalnum() and r.text[:1].isalnum():
                    parts.append(" ")
        parts.append(r.text)
        prev = r
    text = "".join(parts)
    text = re.sub(r"[ \t]+", " ", text).strip()
    # Some producers encode the visual space of ", the" as a kerning gap rather
    # than a space glyph; without this the words fuse ("z,the").
    text = re.sub(r"(?<=[,;:])(?=[A-Za-z(])", " ", text)
    text = re.sub(r"(?<=[\)\]])(?=[A-Za-z])", " ", text)
    x0 = min((r.x0 for r in items), default=0.0)
    x1 = max((r.x1 for r in items), default=0.0)
    return text, x0, x1


def median(values: List[float], default: float = 0.0) -> float:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return default
    n = len(vals)
    mid = n // 2
    if n % 2:
        return float(vals[mid])
    return (vals[mid - 1] + vals[mid]) / 2.0


def quantile(values: List[float], q: float, default: float = 0.0) -> float:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return default
    if q <= 0:
        return float(vals[0])
    if q >= 1:
        return float(vals[-1])
    pos = (len(vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    frac = pos - lo
    return float(vals[lo] * (1 - frac) + vals[hi] * frac)


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def has_math(text: str) -> bool:
    if not text:
        return False
    hits = sum(1 for ch in text if ch in MATH_HINTS)
    return hits >= 2


def parse_locator(text: str) -> Optional[Dict[str, int]]:
    if not isinstance(text, str):
        return None
    m = LOCATOR_RE.match(text.strip())
    if not m:
        return None
    return {
        "page": int(m.group("page")),
        "block": int(m.group("block")),
        "start": int(m.group("start")) if m.group("start") else None,
        "end": int(m.group("end")) if m.group("end") else None,
    }


def filename_stem(path: str) -> str:
    base = os.path.basename(path or "document")
    if "." in base:
        base = base.rsplit(".", 1)[0]
    return base or "document"
