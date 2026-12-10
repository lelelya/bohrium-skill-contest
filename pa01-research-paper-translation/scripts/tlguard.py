# -*- coding: utf-8 -*-
"""tlguard — protect what must not be translated, then audit it afterwards.

Two different things are enforced here:

1. **Placeholders.**  Citations, inline math, measurements and symbols are swapped
   for `[[T1]]`-style tokens before the model sees the paragraph, and restored
   afterwards. A token that does not come back is a hard finding, not a warning.
2. **Independent audit.**  Even when a token is restored, the numbers and citation
   markers of the source and of the restored translation are compared as multisets.
   This catches a model that typed the number itself and got it wrong.

Nothing is "repaired" automatically: a paragraph with a missing number is marked
`needs_review` and the finding is reported, because inventing a position for a lost
citation would be worse than admitting it.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

TOKEN_FMT = "[[T%d]]"
TOKEN_RE = re.compile(r"\[\[\s*T\s*(\d+)\s*\]\]")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
BRACKET_CITE_RE = re.compile(r"\[\s*\d{1,3}(?:\s*[-–—,]\s*\d{1,3})*\s*\]")
PAREN_CITE_RE = re.compile(r"\([^()\n]{1,90}?\b(?:19|20)\d{2}[a-z]?\)")

# One alternation, leftmost-first, so overlapping candidates cannot both match.
_PROTECT_PATTERNS: List[Tuple[str, str]] = [
    ("url", r"https?://[^\s<>\)\]]+"),
    ("code", r"`[^`\n]{1,120}`"),
    ("latex", r"\\(?:cite|citep|citet|ref|eqref|label|textbf|emph)\s*\{[^{}\n]{1,120}\}"),
    ("usd_math", r"\$[^$\n]{1,160}\$"),
    ("bracket_cite", r"\[\s*\d{1,3}(?:\s*[-–—,]\s*\d{1,3})*\s*\]"),
    ("paren_cite", r"\([^()\n]{1,90}?\b(?:19|20)\d{2}[a-z]?\)"),
    ("pval", r"\bp\s*(?:<|>|=|≤|≥)\s*0?\.\d+"),
    ("sci", r"\b\d+(?:\.\d+)?[eE][-+]?\d+\b"),
    ("num_unit", r"\b\d+(?:[.,]\d+)*\s?(?:%|‰|M|B|K|k|ms|µs|ns|GB|MB|TB|KB|pt|°C|°F|Hz|GHz|kW|mm|cm|km|kg|mg|dB|bps|x)(?![A-Za-z])"),
    ("num", r"\b\d+(?:[.,]\d+)+\b"),
    ("power", r"\b10\^[-−]?\d+"),
    ("bigO", r"\bO\([^()\n]{1,40}\)"),
    ("ident", r"\b[A-Za-z][A-Za-z0-9]*(?:(?:_\{[^{}\n]{1,16}\})|(?:\^\{[^{}\n]{1,16}\})|(?:_[A-Za-z0-9]+)|(?:\^[-−]?[A-Za-z0-9]+))+"),
    ("symbol", r"[→←↔≤≥≈≠±×÷∈∉∀∃∂∇∑∏√∞∫αβγδεζηθικλμνξπρστυφχψω]"),
]
_PROTECT_RE = re.compile("|".join(f"(?P<{name}>{pat})" for name, pat in _PROTECT_PATTERNS))


def protect(text: str) -> Tuple[str, Dict[str, str], List[str]]:
    """Replace protected spans with tokens.

    Returns (protected_text, {token: original}, order_of_tokens).
    """
    tokens: Dict[str, str] = {}
    order: List[str] = []
    pieces: List[str] = []
    last = 0
    for match in _PROTECT_RE.finditer(text or ""):
        span = match.group(0)
        if not span:
            continue
        pieces.append(text[last:match.start()])
        token = TOKEN_FMT % (len(tokens) + 1)
        tokens[token] = span
        order.append(token)
        pieces.append(token)
        last = match.end()
    pieces.append((text or "")[last:])
    return "".join(pieces), tokens, order


def restore(target: str, tokens: Dict[str, str]) -> Dict[str, Any]:
    """Put the protected spans back and report what did not come back."""
    used: List[str] = []
    unknown: List[str] = []

    def _sub(match: "re.Match[str]") -> str:
        token = TOKEN_FMT % int(match.group(1))
        if token not in tokens:
            unknown.append(match.group(0))
            return match.group(0)
        used.append(token)
        return tokens[token]

    restored = TOKEN_RE.sub(_sub, target or "")
    missing = []
    typed_directly = []
    for token, original in tokens.items():
        if token in used:
            continue
        if original and original in (target or ""):
            typed_directly.append(token)       # the model typed the span instead of the token
            continue
        missing.append(token)
    leftover = TOKEN_RE.findall(restored or "")
    return {
        "text": restored,
        "used": used,
        "missing": missing,
        "typed_directly": typed_directly,
        "unknown_tokens": unknown,
        "leftover_tokens": leftover,
        "ok": not missing and not unknown and not leftover,
    }


def normalize_number(raw: str) -> str:
    value = raw.strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", value):
        value = value.replace(",", "")
    if re.fullmatch(r"\d+\.\d+", value):
        value = value.rstrip("0").rstrip(".") or "0"
    return value


def numbers(text: str) -> Counter:
    return Counter(normalize_number(m.group(0)) for m in NUM_RE.finditer(text or ""))


def citations(text: str) -> Counter:
    found = [re.sub(r"\s+", "", m.group(0)) for m in BRACKET_CITE_RE.finditer(text or "")]
    found += [re.sub(r"\s+", " ", m.group(0)) for m in PAREN_CITE_RE.finditer(text or "")]
    return Counter(found)


def table_shape(text: str) -> Dict[str, Any]:
    rows = [ln for ln in (text or "").split("\n") if "|" in ln]
    return {"rows": len(rows), "pipes": sum(ln.count("|") for ln in rows)}


def audit(source_text: str, restored_target: str, tokens: Dict[str, str]) -> Dict[str, Any]:
    """Compare what the source contains with what survived into the translation."""
    src_nums, tgt_nums = numbers(source_text), numbers(restored_target)
    missing_nums = sorted((src_nums - tgt_nums).elements())
    added_nums = sorted((tgt_nums - src_nums).elements())
    src_cites, tgt_cites = citations(source_text), citations(restored_target)
    missing_cites = sorted((src_cites - tgt_cites).elements())
    src_shape, tgt_shape = table_shape(source_text), table_shape(restored_target)
    table_ok = True
    if src_shape["rows"] >= 2:
        table_ok = src_shape["pipes"] == tgt_shape["pipes"]
    return {
        "numbers_missing": missing_nums,
        "numbers_added": added_nums,
        "citations_missing": missing_cites,
        "citation_markers_src": sum(src_cites.values()),
        "citation_markers_tgt": sum(tgt_cites.values()),
        "table_shape_ok": table_ok,
        "table_shape": {"source": src_shape, "target": tgt_shape},
        "ok": not missing_nums and not missing_cites and table_ok,
    }


def tooltip(finding: Dict[str, Any]) -> str:
    """One-line human summary of an audit finding (used in needs_review.md)."""
    bits: List[str] = []
    if finding.get("numbers_missing"):
        bits.append("numbers missing: " + ", ".join(finding["numbers_missing"][:6]))
    if finding.get("numbers_added"):
        bits.append("numbers added: " + ", ".join(finding["numbers_added"][:6]))
    if finding.get("citations_missing"):
        bits.append("citation markers missing: " + ", ".join(finding["citations_missing"][:4]))
    if not finding.get("table_shape_ok", True):
        bits.append("table row/pipe structure changed")
    if finding.get("tokens_missing"):
        bits.append("placeholders not returned: " + ", ".join(finding["tokens_missing"][:6]))
    return "; ".join(bits) if bits else "ok"


def is_mostly_cjk(text: str, ratio: float = 0.15) -> bool:
    if not text:
        return False
    letters = [ch for ch in text if not ch.isspace()]
    if not letters:
        return False
    cjk = sum(1 for ch in letters if "\u3400" <= ch <= "\u9fff")
    return cjk / len(letters) >= ratio
