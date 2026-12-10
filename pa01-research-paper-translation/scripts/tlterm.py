# -*- coding: utf-8 -*-
"""tlterm — terminology: find candidates, validate the committed table, enforce it.

The glossary is the one semantic decision the model makes before translating. After
that the table is *mechanical*: every block is scanned for the committed source
terms, the required target form is injected into the batch the model will read, and
the finished translation is scanned again. A block that uses a different wording is
reported, not silently accepted.

Candidate extraction is deliberately conservative: a term is a repeated word or
short phrase that is not a stopword, is not an author name, and is boosted when it
appears in the title or in headings.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

STOPWORDS = set("""
a an the of for and or to in on at by with from as is are was were be been being this that these those
we our it its their they them he she his her which who whom whose not no such than then thus also can
may might will would should could has have had do does did more most less least very between within into
over under about across during using used use uses via per both each other others some any all only just
when where while whose what how why there here same different new two three four five first second third
one ones also however therefore moreover furthermore although though because since while whereas e.g i.e
et al fig figure table section equation eq appendix ref references we'll can't don't isn't it's
""".split())

AUTHOR_STOP = set()

SECTION_WORDS = {"abstract", "introduction", "background", "conclusion", "conclusions",
                 "references", "bibliography", "acknowledgements", "acknowledgments",
                 "appendix", "related work", "experiments", "results", "discussion",
                 "method", "methods", "approach", "evaluation", "analysis", "overview"}

ADVERBS = {"entirely", "significantly", "greatly", "massively", "highly", "particularly",
           "previously", "recently", "typically", "inherently", "successfully", "solely",
           "jointly", "directly", "explicitly", "especially", "including", "being", "having"}

ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,7}\b")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'’\-]*")
EXPANSION_RE = re.compile(r"([A-Z][A-Za-z\-]+(?:\s+[A-Za-z\-]+){1,5})\s*\(([A-Z][A-Z0-9]{1,7})\)")

EN_STOP_SUFFIX = ("ing", "ed", "ly", "ally", "ity", "ies", "ment", "ness", "ance", "ence", "tion", "sion", "ous", "ive", "able", "ible")


# --------------------------------------------------------------------------- #
# candidate extraction
# --------------------------------------------------------------------------- #

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _tokens(text: str) -> List[str]:
    return WORD_RE.findall(text or "")


def _ngrams(words: Sequence[str]) -> Iterable[Tuple[str, int]]:
    for n in (1, 2, 3):
        for i in range(len(words) - n + 1):
            window = [w.lower() for w in words[i:i + n]]
            if n > 1 and (window[0] in STOPWORDS and window[0] not in {"self", "cross"}):
                continue
            if n > 1 and window[1] in STOPWORDS:
                continue
            if window[0].endswith(("-", "'", "’")) or window[-1].endswith(("-", "'", "’")):
                continue
            yield " ".join(window), n


def extract_candidates(
    blocks: List[Any],
    title: str = "",
    authors: Optional[Iterable[str]] = None,
    limit: int = 60,
) -> List[Dict[str, Any]]:
    """Rank glossary candidates from the translatable body of the material."""
    body: List[str] = []
    heading_text: List[str] = []
    for block in blocks:
        if getattr(block, "role", "translate") != "translate":
            continue
        body.append(block.text)
        if block.kind in {"title", "heading"}:
            heading_text.append(block.text)
    full = "\n".join(body)
    head = "\n".join(heading_text) + "\n" + (title or "")

    author_terms = {_norm(a).split()[-1] for a in (authors or []) if a}
    counts: Counter = Counter()
    first_pos: Dict[str, int] = {}
    for pos, line in enumerate(body):
        words = _tokens(line)
        for gram, _n in _ngrams(words):
            counts[gram] += 1
            first_pos.setdefault(gram, pos)
    head_counts: Counter = Counter()
    for gram, _n in _ngrams(_tokens(head)):
        head_counts[gram] += 1
    title_counts: Counter = Counter()
    for gram, _n in _ngrams(_tokens(title or "")):
        title_counts[gram] += 1

    expansions = {}
    for m in EXPANSION_RE.finditer(full):
        expansions[m.group(2)] = m.group(1).strip()

    scored: List[Tuple[float, str]] = []
    for gram, count in counts.items():
        words = gram.split()
        if len(gram) < 3:
            continue
        if all(w in STOPWORDS for w in words):
            continue
        if words[-1] in STOPWORDS or words[-1] in ADVERBS:
            continue
        if gram in SECTION_WORDS or (len(words) == 1 and gram in SECTION_WORDS):
            continue
        if len(words) > 1 and (words[0] in ADVERBS or words[0].endswith("ing")):
            continue
        if gram in author_terms or (len(words) == 1 and gram in author_terms):
            continue
        if len(words) == 1:
            word = words[0]
            if count < 3 and not (word in title_counts or word in head_counts):
                continue
            if len(word) < 4 and gram not in expansions:
                continue
            if re.fullmatch(r"\d+[a-z]*", word):
                continue
            if word.endswith(EN_STOP_SUFFIX) and len(word) < 7 and count < 4:
                continue
        else:
            if count < 2:
                continue
        score = (math.log1p(count) * 2.0
                 + (8.0 if gram in title_counts else 0.0)
                 + (4.0 if gram in head_counts else 0.0)
                 + (2.5 if gram in expansions else 0.0)
                 + 1.5 * (len(words) - 1))
        scored.append((score, gram))

    # acronyms: short, all-caps, repeated, not ordinary words
    for acro, count in Counter(ACRONYM_RE.findall(full)).items():
        if count < 2 or len(acro) < 2:
            continue
        if acro.lower() in STOPWORDS or acro in {"THE", "AND", "FOR", "WITH", "FROM", "THIS", "THAT"}:
            continue
        score = 4.0 + math.log1p(count) * 2.0 + (6.0 if acro in title_counts else 0.0) + (3.0 if acro in head_counts else 0.0)
        scored.append((score, acro.lower()))

    scored.sort(key=lambda t: (-t[0], t[1]))

    # drop a shorter candidate when a longer one almost always contains it
    def _singular(word: str) -> str:
        if word.endswith("s") and not word.endswith(("ss", "is", "us", "sis")):
            return word[:-1]
        return word

    chosen: List[str] = []
    seen_keys: set = set()
    for _score, gram in scored:
        key = " ".join(_singular(w) for w in gram.split())
        if key in seen_keys:
            continue
        if any(gram != other and gram in other and counts[gram] <= counts[other] * 1.6 for other in chosen):
            continue
        seen_keys.add(key)
        chosen.append(gram)
        if len(chosen) >= max(limit * 2, 40):
            break

    out: List[Dict[str, Any]] = []
    for gram in chosen[:limit]:
        occurrences = [m.start() for m in re.finditer(re.escape(gram), full, re.I)]
        context = ""
        if occurrences:
            start = max(0, occurrences[0] - 60)
            context = full[start:occurrences[0] + len(gram) + 60].replace("\n", " ")
        out.append({
            "source": gram,
            "count": int(counts.get(gram, 0)),
            "in_title": bool(title_counts.get(gram)),
            "in_headings": int(head_counts.get(gram, 0)),
            "acronym_of": expansions.get(gram.upper(), "") or "",
            "context": re.sub(r"\s+", " ", context).strip(),
        })
    return out


# --------------------------------------------------------------------------- #
# committed glossary: load + validate
# --------------------------------------------------------------------------- #

FIELD_ALIASES = {
    "source": ("source", "term", "src", "en", "sourceterm", "source_term", "原文", "术语"),
    "target": ("target", "translation", "zh", "target_term", "译名", "译文"),
    "keep_english": ("keep_english", "keep", "verbatim", "保留英文"),
    "basis": ("basis", "reason", "note", "依据", "说明"),
    "aliases": ("aliases", "variants", "forms"),
}


def _pick(record: Dict[str, Any], field: str) -> Any:
    for key in FIELD_ALIASES[field]:
        for existing in record:
            if existing.lower().replace(" ", "_") == key:
                return record[existing]
    return None


def load_glossary(path: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    import json
    import os
    issues: List[str] = []
    if not os.path.isfile(path):
        return [], [f"glossary file not written yet: {path}"]
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return [], [f"glossary.json unreadable: {type(exc).__name__}: {exc}"]
    raw_terms = data.get("terms") if isinstance(data, dict) else data
    if not isinstance(raw_terms, list):
        return [], ["glossary.json has no terms array"]
    terms: List[Dict[str, Any]] = []
    seen = set()
    for record in raw_terms:
        if not isinstance(record, dict):
            continue
        source = str(_pick(record, "source") or "").strip()
        target = str(_pick(record, "target") or "").strip()
        keep = bool(_pick(record, "keep_english") or not target)
        basis = str(_pick(record, "basis") or "").strip()
        aliases = _pick(record, "aliases")
        aliases = [str(a).strip() for a in aliases] if isinstance(aliases, list) else []
        if not source:
            issues.append("a glossary entry has no source term and was dropped")
            continue
        key = source.lower()
        if key in seen:
            issues.append(f"duplicate glossary entry dropped: {source}")
            continue
        seen.add(key)
        if not target and not keep:
            issues.append(f"glossary entry without target and without keep_english: {source}")
            continue
        terms.append({"source": source, "target": target, "keep_english": keep,
                      "basis": basis, "aliases": aliases})
    if len(terms) > 80:
        issues.append(f"glossary truncated from {len(terms)} to 80 entries")
        terms = terms[:80]
    if not terms:
        issues.append("glossary contains no usable entry")
    return terms, issues


def validate_glossary(terms: List[Dict[str, Any]], source_text: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Drop entries whose term cannot be found in the material (no invented terms)."""
    issues: List[str] = []
    kept: List[Dict[str, Any]] = []
    for term in terms:
        pattern = term_pattern(term["source"])
        hits = len(pattern.findall(source_text or ""))
        if hits == 0:
            issues.append(f"glossary term not found in the material, dropped: {term['source']}")
            continue
        term["occurrences"] = hits
        kept.append(term)
    return kept, issues


def term_pattern(source: str) -> "re.Pattern[str]":
    escaped = re.escape(source)
    if " " in source or "-" in source:
        return re.compile(escaped, re.I)
    return re.compile(r"\b" + escaped + r"(?:s|es)?\b", re.I)


def terms_for_text(text: str, terms: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    hit = []
    for term in terms:
        if term_pattern(term["source"]).search(text or ""):
            hit.append(term)
    return hit


# --------------------------------------------------------------------------- #
# enforcement
# --------------------------------------------------------------------------- #

def required_form(term: Dict[str, Any]) -> str:
    return term["source"] if term.get("keep_english") else term["target"]


def check_block(source: str, target: str, terms: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Which committed terms appear in this source, and did the target honour them?"""
    findings = []
    for term in terms:
        if not term_pattern(term["source"]).search(source or ""):
            continue
        required = required_form(term)
        if not required:
            continue
        ok = required.lower() in (target or "").lower()
        findings.append({
            "term": term["source"],
            "required": required,
            "keep_english": bool(term.get("keep_english")),
            "ok": ok,
        })
    return findings


def summarize_consistency(block_findings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """`block_findings` is a list of {"bid": ..., "findings": [...]} records."""
    def findings(block: Dict[str, Any]) -> List[Dict[str, Any]]:
        got = block.get("findings")
        return got if isinstance(got, list) else []

    applicable = sum(len(findings(b)) for b in block_findings)
    satisfied = sum(1 for b in block_findings for item in findings(b) if item.get("ok"))
    violations = [
        {"bid": b.get("bid", ""), "term": item["term"], "required": item["required"]}
        for b in block_findings for item in findings(b) if not item.get("ok")
    ]
    return {
        "applicable": applicable,
        "satisfied": satisfied,
        "violations": violations,
        "rate": round(satisfied / applicable, 4) if applicable else 1.0,
    }
