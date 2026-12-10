# -*- coding: utf-8 -*-
"""extract — deterministic entity and relation extraction with verbatim evidence.

Design rules (each one exists to answer a specific failure mode of a bare agent):

  * an entity exists only if its surface form occurs in the text; every node keeps the
    paragraph ids and character spans where it occurs, so nothing can be "added from
    common knowledge";
  * a relation exists only if ONE sentence contains both entities and an explicit verb
    pattern between them; co-occurrence is recorded separately as a non-edge candidate;
  * direction is decided by the pattern (active/passive), and the rule that decided it is
    stored with the edge;
  * conditions ("on WMT14", "at 25 °C") travel with the edge instead of being averaged away;
  * stance separates the authors' own claim from something they report about others.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .lexicon import vocab
from .reader import Paragraph, sentences

MAX_EVIDENCE_PER_NODE = 4
MAX_EVIDENCE_PER_EDGE = 3
MAX_GAP_WORDS = 18
PLURAL_EXCEPTIONS = {
    "analysis", "basis", "series", "physics", "mathematics", "statistics", "news", "species",
    "diabetes", "tuberculosis", "sepsis", "crisis", "hypothesis", "focus", "consensus", "virus",
    "bias", "class", "loss", "process", "access", "progress", "disease", "release", "increase",
    "decrease", "case", "noise", "usage", "mass", "stress", "gas", "glass", "atlas", "davis",
}
STOP_HEAD = {"of", "for", "and", "the", "in", "with", "on", "to", "a", "an", "by", "from", "using",
             "based", "via", "at", "as", "or", "that", "which", "is", "are", "was", "were"}
TAIL_STOP = {"because", "which", "that", "than", "with", "in", "on", "for", "from", "as", "when",
             "while", "and", "or", "but", "so", "to", "is", "are", "was", "were", "has", "have",
             "had", "by", "at", "of", "it", "its", "this", "these", "those", "the", "a", "an",
             "our", "their", "we", "they", "not", "using", "based", "via", "also", "however",
             "whereas", "although", "if", "then", "thus", "hence", "may", "might", "can", "could",
             "should", "would", "will", "must", "both", "each", "all", "any", "some"}
# prepositions that must not be crossed while growing a noun phrase backwards; the ones that
# legitimately appear inside a name ("Institute of Technology", "Center for Disease Control")
# are deliberately absent.
PREP_BREAK = {"by", "as", "into", "onto", "upon", "including", "such", "via", "using",
              "based", "within", "between", "during", "after", "before", "than", "through",
              "across", "among", "without", "about", "above", "below", "over", "under", "per",
              "et", "al", "vs", "versus", "e.g", "i.e", "also", "both", "towards", "toward",
              "against", "despite", "except", "like", "unlike", "whether", "where", "whose"}
# connectors that may legitimately sit inside a multi-word name
INNER_ALLOWED = {"of", "for", "and", "in", "on", "with", "to", "from", "the", "a", "an"}
ACRONYM_PAREN = re.compile(r"\(\s*([A-Za-z][A-Za-z0-9\-/]{1,9}s?)\s*\)")
ACRONYM_LEAD = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9\-]{1,9})\s*\(\s*([A-Za-z][^()]{3,90}?)\s*\)")
CITATION = re.compile(r"(?<![A-Za-z0-9])([A-Z][a-z]{2,}(?:\s+(?:et\s+al\.?|and\s+[A-Z][a-z]{2,}|&\s*[A-Z][a-z]{2,}))?)")
NUM = re.compile(r"(?<![A-Za-z0-9.])(\d{1,4}(?:\.\d+)?)\s?(%|percent\b|×|x\b)?")
CONCLUSION = re.compile(
    r"\b(?:we|our\s+\w+|this\s+(?:study|paper|work|analysis|model)|these\s+(?:results|findings|data)|"
    r"the\s+(?:results?|findings?|data|analysis|experiments?|ablation))\s+"
    r"(?:show|shows|showed|shown|find|finds|found|demonstrate|demonstrates|demonstrated|suggest|suggests|"
    r"suggested|indicate|indicates|indicated|conclude|concludes|concluded|observe|observed|report|reports|"
    r"reveal|reveals|revealed|confirm|confirms|confirmed)\s+that\b",
    re.IGNORECASE)
CONTEXT_PATTERNS = (
    ("method", re.compile(r"\b(?:we|authors?)\s+(?:propose[sd]?|present[sd]?|develop(?:s|ed)?|introduce[sd]?|"
                          r"use[sd]?|adopt(?:s|ed)?|apply|applies|applied|employ(?:s|ed)?|design(?:s|ed)?)\s+"
                          r"(?:a|an|the|our|its)?\s*([A-Za-z][A-Za-z0-9\-]{2,}(?:\s+[A-Za-z][A-Za-z0-9\-]{2,}){0,4})", re.IGNORECASE)),
    ("dataset", re.compile(r"\b(?:on|using|with|from|in)\s+(?:the\s+)?([A-Z][A-Za-z0-9\-]{1,}(?:\s+[A-Z0-9][A-Za-z0-9\-]*){0,3})\s+"
                           r"(?:dataset|datasets|corpus|benchmark|database|cohort|suite)\b")),
    ("material", re.compile(r"\b([A-Z][A-Za-z0-9\-]{1,}(?:\s+[a-z][A-Za-z0-9\-]{2,}){0,3})\s+"
                            r"(?:reagent|sample|solution|material|film|electrode|nanoparticle|catalyst|substrate)\b")),
)
RELATION_WORDS = {
    "uses": re.compile(r"\b(?:use[sd]?|using|employ\w*|adopt\w*|appl(?:y|ies|ied|ying)|utili[sz]\w*|leverag\w*|"
                       r"rel(?:y|ies|ied|ying)\s+on|base[sd]?\s+on|built\s+(?:on|upon)|builds\s+on|"
                       r"train(?:s|ed|ing)?\s+(?:on|with|using)|incorporat\w*|implement\w*|model(?:s|led|ling)?\s+with)\b",
                       re.IGNORECASE),
    "compares_with": re.compile(r"\b(?:compar\w*|versus|vs\.?|against|relative\s+to)\b", re.IGNORECASE),
    "outperforms": re.compile(r"\b(?:outperform\w*|surpass\w*|exceed\w*|better\s+than|superior\s+to|"
                              r"higher\s+than|lower\s+than|worse\s+than|inferior\s+to|beat\w*|ahead\s+of)\b",
                              re.IGNORECASE),
    "improves": re.compile(r"\b(?:improv\w*|enhanc\w*|boost\w*|increas\w*|reduc\w*|lower(?:s|ed|ing)?\b|"
                           r"rais(?:e|es|ed|ing)|decreas\w*|accelerat\w*)\b", re.IGNORECASE),
    "evaluates_on": re.compile(r"\b(?:evaluat\w*|test\w*|validat\w*|assess\w*|benchmark\w*|measur\w*|"
                               r"experiment\w*|realis\w*|reproduc\w*)\b", re.IGNORECASE),
    "supports": re.compile(r"\b(?:support\w*|consistent\s+with|corroborat\w*|confirm\w*|agree\w*\s+with|"
                           r"in\s+line\s+with)\b", re.IGNORECASE),
    "contradicts": re.compile(r"\b(?:contradict\w*|inconsistent\s+with|contrary\s+to|in\s+contrast\s+to|"
                              r"conflict\w*\s+with|disagree\w*\s+with|at\s+odds\s+with|"
                              r"(?:does|do)\s+not\s+support|failed\s+to\s+reproduce)\b", re.IGNORECASE),
}
PASSIVE = re.compile(r"\b(?:is|are|was|were|been|being|has\s+been|have\s+been)\s+(?:\w+ed|used|built|trained|"
                     r"tested|evaluated|applied|employed|adopted|measured|validated)\b", re.IGNORECASE)
NEGATION = re.compile(r"\b(?:not|no|never|none|without|fail(?:s|ed)?\s+to|cannot|unable)\b", re.IGNORECASE)
CONDITION_RE = re.compile(
    r"\b(on|for|under|in|with|when|among|during|within|at|across)\s+"
    r"((?:the\s+|a\s+|an\s+)?[A-Za-z0-9][^,;:.()]{2,60}?)(?=[,;.)]|$)")
# semantic guard: a metric can be improved or measured, but it does not use, test or beat anything
AGENTIVE = {"uses", "evaluates_on", "improves", "outperforms", "based_on"}
NON_AGENT_SUBJECTS = {"metric", "conclusion"}


DETERMINERS = {"the", "a", "an", "this", "these", "those", "its", "their", "our", "we", "such", "each", "both"}
# Words that end a noun phrase while scanning backwards from "(ACRONYM)". Function words that
# legitimately live *inside* a name ("Institute of Technology") are deliberately absent.
PHRASE_BREAK = {
    "we", "our", "us", "i", "they", "their", "it", "this", "these", "those", "that", "which",
    "who", "whom", "whose", "is", "are", "was", "were", "be", "been", "being", "has", "have",
    "had", "do", "does", "did", "can", "could", "may", "might", "must", "should", "would", "will",
    "shall", "not", "no", "also", "however", "therefore", "thus", "hence", "then", "than",
    "while", "whereas", "when", "where", "if", "because", "since", "although", "both", "each",
    "all", "any", "some", "more", "most", "less", "least", "same", "other", "another", "only",
    "very", "well", "much", "many", "few", "several", "higher", "lower", "better", "worse",
    "used", "use", "uses", "using", "proposed", "propose", "proposes", "called", "termed", "named",
    "denoted", "known", "referred", "described", "reported", "observed", "found", "show", "shows",
    "showed", "shown", "indicate", "indicates", "suggest", "suggests", "evaluate", "evaluates",
    "evaluated", "train", "trained", "test", "tested", "compare", "compared", "compares",
    "achieve", "achieved", "achieves", "reach", "reached", "obtain", "obtained", "improve",
    "improved", "improves", "reduce", "reduced", "measure", "measured", "estimate", "estimated",
    "predict", "predicted", "present", "presented", "introduce", "introduced", "develop",
    "developed", "design", "designed", "adopt", "adopted", "apply", "applied", "employ", "employed",
    "utilize", "utilise", "utilized", "utilised", "implement", "implemented", "perform", "performed",
    "require", "required", "follow", "follows", "followed", "include", "includes", "included",
    "contain", "contains", "contained", "consist", "consists", "consisted", "form", "forms",
    "formed", "define", "defined", "defines", "give", "gives", "gave", "given", "take", "takes",
    "took", "make", "makes", "made", "allow", "allows", "allowed", "provide", "provides",
    "provided", "support", "supports", "supported", "yield", "yields", "yielded",
}


def norm_key(name: str) -> str:
    text = (name or "").lower()
    text = text.replace("'", "").replace("\u2019", "")          # alzheimer's -> alzheimers
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    words = text.split()
    while words and words[0] in DETERMINERS:
        words.pop(0)
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        if words[-1] not in PLURAL_EXCEPTIONS:
            words[-1] = words[-1][:-1]
    return " ".join(words)


def _uppish(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2:
        return False
    upper = sum(1 for c in letters if c.isupper())
    return upper >= 2 and upper >= len(letters) * 0.6


@dataclass
class Mention:
    key: str
    surface: str
    etype: str
    start: int
    end: int
    para: Paragraph
    basis: str
    confidence: float
    detail: dict = field(default_factory=dict)


@dataclass
class Node:
    key: str                       # source-scoped key: "<source_id>\x00<ref>"
    etype: str
    canonical: str
    ref: str = ""                  # source-independent normalised name
    mentions: list[Mention] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)     # form -> basis
    expansion: str | None = None
    acronym: str | None = None
    confidence: float = 0.8
    basis: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    id: str = ""
    conclusion_text: str | None = None
    merged_from: list[str] = field(default_factory=list)
    merge_basis: list[dict] = field(default_factory=list)
    instances_distinct: bool = False

    def add_mention(self, mention: Mention) -> None:
        self.mentions.append(mention)
        if mention.para.source_id not in self.sources:
            self.sources.append(mention.para.source_id)
        if mention.basis not in self.basis:
            self.basis.append(mention.basis)
        self.confidence = max(self.confidence, mention.confidence)

    def evidence(self, limit: int = MAX_EVIDENCE_PER_NODE) -> list[dict]:
        seen: set[tuple[str, str]] = set()
        out: list[dict] = []
        for mention in sorted(self.mentions, key=lambda m: (m.para.order, m.start)):
            para = mention.para
            sent = _sentence_around(para, mention.start, mention.end)
            locator_key = (para.source_id, para.paragraph_id)
            if locator_key in seen:
                continue
            seen.add(locator_key)
            out.append(_evidence(para, sent[0], sent[1], mention.basis))
            if len(out) >= limit:
                break
        return out


def _sentence_around(para: Paragraph, start: int, end: int) -> tuple[int, int]:
    for s, e in sentences(para):
        if s <= start < e or s < end <= e:
            return (s, e)
    return (max(0, start - 120), min(len(para.norm), end + 120))


def _evidence(para: Paragraph, start: int, end: int, strength: str) -> dict:
    cs, ce = para.span(start, end)
    quote = para.text[cs:ce]
    kind = "jats_paragraph_id" if para.locator_kind == "jats_paragraph_id" else para.locator_kind
    return {
        "source_id": para.source_id,
        "paragraph_id": para.paragraph_id,
        "section": para.section,
        "quote": quote,
        "char_start": cs,
        "char_end": ce,
        "locator": f"{para.source_id}#{para.paragraph_id}:c{cs}-{ce}",
        "locator_kind": kind,
        "strength": strength,
        "evidence_kind": para.kind,
    }


# --------------------------------------------------------------------------- #
# mentions
# --------------------------------------------------------------------------- #

def _add(nodes: dict[str, Node], surface: str, etype: str, para: Paragraph, start: int, end: int,
         basis: str, confidence: float, detail: dict | None = None) -> Mention:
    """Register one mention. Keys are source-scoped on purpose: the cross-paper merge is an
    explicit, recorded decision taken later by `align`, never a silent dictionary collision."""
    ref = norm_key(surface)
    key = f"{para.source_id}\x00{ref}"
    node = nodes.get(key)
    detail = detail or {}
    if node is None:
        node = Node(key=key, etype=etype, canonical=surface, ref=ref, confidence=confidence,
                    expansion=detail.get("expansion"), acronym=detail.get("acronym"))
        nodes[key] = node
    elif node.etype in {"concept", "researcher"} and etype not in {"concept", "researcher"}:
        node.etype = etype
    if surface != node.canonical and surface.lower() not in {a.lower() for a in node.aliases}:
        node.aliases[surface] = basis
    if detail.get("expansion") and not node.expansion:
        node.expansion = detail["expansion"]
    if detail.get("acronym") and not node.acronym:
        node.acronym = detail["acronym"]
    mention = Mention(key=key, surface=surface, etype=etype, start=start, end=end, para=para,
                      basis=basis, confidence=confidence, detail=dict(detail))
    node.add_mention(mention)
    return mention


def find_acronyms(text: str) -> list[dict]:
    """(full form, acronym) pairs whose initials actually match — nothing else accepted.

    The expansion is grown leftwards only through capitalised words and inner function
    words, so "we evaluate the convolutional neural network (CNN)" yields the noun phrase
    and never the whole clause.
    """
    out: list[dict] = []
    for m in ACRONYM_PAREN.finditer(text):
        acr = m.group(1)
        if not _uppish(acr):
            continue
        window = text[max(0, m.start() - 170):m.start()]
        cut = max(window.rfind(". "), window.rfind("; "), window.rfind(": "), window.rfind("! "),
                  window.rfind(", "), window.rfind(" )"))
        offset = max(0, m.start() - 170) + (cut + 2 if cut >= 0 else 0)
        if cut >= 0:
            window = window[cut + 2:]
        words = [(w.group(0), w.start() + offset, w.end() + offset)
                 for w in re.finditer(r"[A-Za-z][A-Za-z0-9\-']*", window)]
        kept: list[tuple[str, int, int]] = []
        for word, start, end in reversed(words):
            low = word.lower()
            if not word[0].isupper():
                if low in INNER_ALLOWED:
                    kept.append((word, start, end))
                    continue
                if low in PHRASE_BREAK or low in PREP_BREAK:
                    break
            kept.append((word, start, end))
        kept.reverse()
        while kept and kept[0][0].lower() in DETERMINERS:
            kept.pop(0)
        if len(kept) < 2:
            continue
        best = None
        # shortest expansion whose initials match: "gray matter (GM)", not the whole clause
        for n in range(2, min(len(kept), 8) + 1):
            cand = kept[-n:]
            if _initials(acr, [c[0] for c in cand]):
                best = cand
                break
        if not best:
            continue
        full = text[best[0][1]:best[-1][2]].strip()
        out.append({"full": full, "acronym": acr,
                    "full_start": best[0][1], "full_end": best[-1][2],
                    "acr_start": m.start(1), "acr_end": m.end(1)})
    for m in ACRONYM_LEAD.finditer(text):
        acr, expansion = m.group(1), m.group(2)
        if not _uppish(acr):
            continue
        words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]*", expansion)]
        while words and words[0].lower() in DETERMINERS:
            words.pop(0)
        if len(words) < 2 or not _initials(acr, words):
            continue
        if sum(1 for w in words if w[0].isupper()) < max(2, len(words) - 1):
            continue
        full = " ".join(words)
        start = text.find(words[0], m.start(2), m.end(2))
        out.append({"full": full, "acronym": acr,
                    "full_start": start if start >= 0 else m.start(2),
                    "full_end": (start + len(full)) if start >= 0 else m.end(2),
                    "acr_start": m.start(1), "acr_end": m.end(1)})
    seen: set[tuple[str, str]] = set()
    unique = []
    for item in out:
        key = (norm_key(item["full"]), item["acronym"].lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _initials(acronym: str, words: Iterable[str]) -> bool:
    letters = [c.lower() for c in acronym if c.isalnum()]
    if not letters or len(words) < 2:
        return False
    wi = li = 0
    while li < len(letters) and wi < len(words):
        word = re.sub(r"[^a-z0-9]", "", str(words[wi]).lower())
        if not word:
            wi += 1
            continue
        if word[0] == letters[li]:
            li += 1
        wi += 1
    return li == len(letters)


def _type_for_expansion(expansion: str) -> str:
    v = vocab()
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]*", expansion) if w.lower() not in STOP_HEAD]
    if not words:
        return "concept"
    for word in reversed(words):
        etype = v.type_for_head(word)
        if etype:
            return etype
    joined = " ".join(words).lower()
    for etype, markers in (("method", v.method_markers), ("task", v.task_markers),
                           ("metric", v.metric_markers), ("dataset", v.dataset_markers),
                           ("material", v.material_markers)):
        if any(re.search(rf"(?<![a-z]){re.escape(m)}(?![a-z])", joined) for m in markers):
            return etype
    return "concept"


def _trim_phrase(phrase: str) -> str:
    """Drop trailing function words a greedy capture swept up ("CNN because" -> "CNN")."""
    words = phrase.strip(" .-").split()
    while words and words[-1].lower().strip(",.;:") in TAIL_STOP:
        words.pop()
    return " ".join(words)


def _mentions_for_paragraph(para: Paragraph, nodes: dict[str, Node]) -> list[Mention]:
    text = para.norm
    v = vocab()
    local: list[Mention] = []

    # 1) acronym definitions: full form + acronym become one node
    for item in find_acronyms(text):
        etype = _type_for_expansion(item["full"])
        node_mention = _add(nodes, item["full"], etype, para, item["full_start"], item["full_end"],
                            "acronym_definition", 0.92,
                            {"expansion": item["full"], "acronym": item["acronym"]})
        node = nodes[node_mention.key]
        if item["acronym"].lower() not in {a.lower() for a in node.aliases}:
            node.aliases[item["acronym"]] = "acronym_of_same_definition"
        local.append(node_mention)
        local.append(Mention(key=node_mention.key, surface=item["acronym"], etype=etype,
                             start=item["acr_start"], end=item["acr_end"], para=para,
                             basis="acronym_definition", confidence=0.92))

    # 2) controlled vocabulary hits
    for etype, surface, start, end in v.term_hits(text):
        local.append(_add(nodes, surface, etype, para, start, end, "lexicon", 0.85))

    # 3) context-typed phrases (kept only if the phrase recurs in the case — see extract())
    for etype, pattern in CONTEXT_PATTERNS:
        for m in pattern.finditer(text):
            phrase = _trim_phrase(m.group(1))
            if len(phrase) < 4 or len(phrase) > 60:
                continue
            if phrase.lower() in v.stop_terms:
                continue
            if not norm_key(phrase):
                continue
            end = m.start(1) + len(phrase)
            local.append(Mention(key=f"{para.source_id}\x00{norm_key(phrase)}", surface=phrase,
                                 etype=etype, start=m.start(1), end=end, para=para,
                                 basis="context_typed", confidence=0.62))

    # 4) cited researchers — the only kind of researcher with paragraph evidence
    for m in CITATION.finditer(text):
        surface = m.group(1).strip()
        if not re.search(r"\bet\s+al", surface) and not re.search(r"\b(?:and|&)\b", surface):
            continue  # a bare capitalised word is far too weak to be a cited author
        if norm_key(surface) in {"we", "the"}:
            continue
        local.append(_add(nodes, surface, "researcher", para, m.start(1), m.end(1), "citation", 0.6))
    return local


def _dedupe_overlaps(mentions: list[Mention]) -> list[Mention]:
    priority = {"acronym_definition": 4, "lexicon": 3, "citation": 2, "context_typed": 1}
    ordered = sorted(mentions, key=lambda m: (m.start, -priority.get(m.basis, 0),
                                              -(m.end - m.start), m.key))
    out: list[Mention] = []
    for mention in ordered:
        if any(not (mention.end <= kept.start or mention.start >= kept.end) and mention.key != kept.key
               for kept in out):
            continue
        if any(mention.key == kept.key and mention.start == kept.start for kept in out):
            continue
        out.append(mention)
    return out


# --------------------------------------------------------------------------- #
# relations
# --------------------------------------------------------------------------- #

def _match_relation(gap: str) -> tuple[str, bool] | None:
    best: tuple[str, bool] | None = None
    for rtype, pattern in RELATION_WORDS.items():
        if pattern.search(gap):
            if best is None:
                best = (rtype, False)
    if best is None:
        return None
    if PASSIVE.search(gap) and re.search(r"\bby\b", gap):
        return (best[0], True)
    return best


def _condition_spans(text: str, start: int, end: int, limit: int = 2) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for m in CONDITION_RE.finditer(text[start:end]):
        spans.append((start + m.start(2), start + m.end(2)))
        if len(spans) >= limit:
            break
    return spans


def _stance_for(sentence_text: str, subject: Node, para: Paragraph) -> str:
    low = sentence_text.lower()
    if subject.etype == "researcher":
        return "reported"
    if any(marker in low for marker in ("et al", "according to", "was reported", "were reported")):
        return "reported"
    if re.search(r"\b(we|our|here)\b", low) or para.section in {"results", "discussion", "conclusion"}:
        return "author_claim"
    return "unattributed"


def _relations_for_paragraph(para: Paragraph, local: list[Mention], nodes: dict[str, Node],
                             edges: dict[tuple[str, str, str], dict],
                             candidates: list[dict]) -> None:
    text = para.norm
    local = sorted(local, key=lambda m: (m.start, m.end))
    for sent_start, sent_end in sentences(para):
        inside = [m for m in local if sent_start <= m.start < sent_end]
        if len(inside) < 2:
            continue
        sent_text = text[sent_start:sent_end]
        for i in range(len(inside)):
            for j in range(i + 1, len(inside)):
                head, tail = inside[i], inside[j]
                if head.key == tail.key:
                    continue
                gap = text[head.end:tail.start]
                if not gap.strip():
                    continue
                if len(gap.split()) > MAX_GAP_WORDS:
                    continue
                if any(head.end <= other.start and other.end <= tail.start for other in inside):
                    continue
                match = _match_relation(gap)
                if not match:
                    if len(gap.split()) <= 6:
                        candidates.append({
                            "subject": head.key, "object": tail.key,
                            "source_id": para.source_id, "paragraph_id": para.paragraph_id,
                            "reason": "co_mention_only",
                            "note": "entities share a sentence but no explicit relation verb sits between them",
                            "quote": para.text[para.span(sent_start, sent_end)[0]:para.span(sent_start, sent_end)[1]][:400],
                        })
                    continue
                rtype, reversed_ = match
                subj, obj = (tail, head) if reversed_ else (head, tail)
                if subj.key == obj.key:
                    continue
                if rtype in AGENTIVE and subj.etype in NON_AGENT_SUBJECTS:
                    candidates.append({
                        "subject": subj.key, "object": obj.key,
                        "source_id": para.source_id, "paragraph_id": para.paragraph_id,
                        "reason": "implausible_type_combination",
                        "note": f"a {subj.etype} cannot be the agent of '{rtype}'; not turned into an edge",
                        "quote": para.verbatim(sent_start, sent_end)[:400],
                    })
                    continue
                key = (subj.key, rtype, obj.key)
                evidence = _evidence(para, sent_start, sent_end, "direct" if len(gap.split()) <= 8 else "weak")
                condition_list = [
                    {"text": para.verbatim(cs, ce),
                     "locator": f"{para.source_id}#{para.paragraph_id}:c{para.span(cs, ce)[0]}-{para.span(cs, ce)[1]}"}
                    for cs, ce in _condition_spans(text, tail.end, sent_end)
                ]
                polarity = "negative" if NEGATION.search(gap) else "positive"
                stance = _stance_for(sent_text, subj, para)
                edge = edges.get(key)
                if edge is None:
                    edges[key] = {
                        "type": rtype,
                        "subject_key": subj.key,
                        "object_key": obj.key,
                        "direction": "subject_to_object",
                        "direction_rule": ("passive: grammatical object precedes 'by' + agent"
                                           if reversed_ else "active: first entity precedes the verb"),
                        "polarity": polarity,
                        "stance": stance,
                        "evidence_strength": evidence["strength"],
                        "conditions": condition_list,
                        "evidence": [evidence],
                        "confidence": 0.82 if evidence["strength"] == "direct" else 0.6,
                    }
                else:
                    if len(edge["evidence"]) < MAX_EVIDENCE_PER_EDGE:
                        edge["evidence"].append(evidence)
                    for cond in condition_list:
                        if cond not in edge["conditions"]:
                            edge["conditions"].append(cond)
                    if stance == "reported":
                        edge["stance"] = "reported"
                    if evidence["strength"] == "direct":
                        edge["evidence_strength"] = "direct"
                        edge["confidence"] = max(edge["confidence"], 0.82)


# --------------------------------------------------------------------------- #
# observations (metric -> value), and the numeric disagreement detector
# --------------------------------------------------------------------------- #

def _observations(para: Paragraph, local: list[Mention], nodes: dict[str, Node]) -> list[dict]:
    """Bind a number to a metric *and* to the object it was measured on.

    "accuracy of 91.4% for the CNN" and "accuracy of 84.0% for the SVM" are different
    observations, not two values of one thing; keeping `observed_on` is what stops the
    cross-paper step from ever averaging conditions away.
    """
    text = para.norm
    out: list[dict] = []
    metrics = [m for m in local if m.etype == "metric"]
    if not metrics:
        return out
    delta_units = re.compile(r"^\s*(?:percentage\s+points?|points?|times|fold|x\b|years?|ms|s\b)", re.I)
    for sent_start, sent_end in sentences(para):
        sent = text[sent_start:sent_end]
        sent_metrics = [m for m in metrics if sent_start <= m.start < sent_end]
        if not sent_metrics:
            continue
        subjects = [m for m in local if m.etype != "metric" and m.end > m.start]
        for num in NUM.finditer(sent):
            value = num.group(1)
            unit = (num.group(2) or "").strip()
            tail = sent[num.end():num.end() + 26]
            if delta_units.match(tail):
                continue
            if not unit and "." not in value:
                continue  # a bare integer is a year, a count or a section number too often
            abs_start = sent_start + num.start(1)
            metric = min(sent_metrics, key=lambda m: abs(abs_start - m.end))
            if abs(abs_start - metric.end) > 90:
                continue
            subject = None
            backward = [m for m in subjects if m.end <= abs_start and abs_start - m.end <= 90]
            if backward:
                subject = max(backward, key=lambda m: m.end)
            else:
                forward = [m for m in subjects if m.start >= num.end() and m.start - (sent_start + num.end()) <= 40]
                if forward:
                    subject = min(forward, key=lambda m: m.start)
            cs, ce = para.span(sent_start, sent_end)
            out.append({
                "metric_key": metric.key,
                "metric_ref": nodes[metric.key].ref,
                "metric": metric.surface,
                "observed_on_key": subject.key if subject else None,
                "observed_on": subject.surface if subject else None,
                "value_raw": value + (unit if unit in {"%", "percent"} else ""),
                "value_num": float(value),
                "unit": "%" if unit in {"%", "percent"} else (unit or None),
                "source_id": para.source_id,
                "paragraph_id": para.paragraph_id,
                "section": para.section,
                "quote": para.text[cs:ce],
                "locator": f"{para.source_id}#{para.paragraph_id}:c{cs}-{ce}",
            })
    return out


def _context_overlap(a: dict, b: dict) -> float:
    """Token overlap of two evidence sentences with all numbers removed."""
    stop = {"the", "a", "an", "of", "and", "in", "on", "for", "to", "with", "was", "were", "is",
            "are", "we", "our", "that", "this", "as", "by", "at", "from", "than", "which"}
    def toks(item):
        return {t for t in re.findall(r"[a-z][a-z\-]{2,}", re.sub(r"\d+(?:\.\d+)?", " ", item["quote"].lower()))
                if t not in stop}
    sa, sb = toks(a), toks(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #

def _merge_intra_source(nodes: dict[str, Node], para_mentions: dict[int, list[Mention]]) -> list[dict]:
    """Inside one paper, an acronym and its expansion are the same object.

    Without this, "CNN" hits from the vocabulary and "convolutional neural network" from the
    in-text definition stay two nodes in the same paper — the duplicate-node failure the task
    explicitly penalises. The merge is local (one paper) and its basis is recorded.
    """
    merges: list[dict] = []
    for key in sorted(nodes):
        node = nodes.get(key)
        if not node or not node.acronym:
            continue
        source_id = key.split("\x00", 1)[0]
        target_key = f"{source_id}\x00{norm_key(node.acronym)}"
        target = nodes.get(target_key)
        if target is None or target is node:
            continue
        node.aliases[target.canonical] = "in_text_acronym_definition"
        for surface in target.aliases:
            node.aliases.setdefault(surface, "in_text_acronym_definition")
        for mention in target.mentions:
            mention.key = node.key
            node.mentions.append(mention)
        if target.conclusion_text and not node.conclusion_text:
            node.conclusion_text = target.conclusion_text
        node.sources = sorted(set(node.sources) | set(target.sources))
        node.basis = sorted(set(node.basis) | set(target.basis) | {"in_text_acronym_definition"})
        for mentions in para_mentions.values():
            for mention in mentions:
                if mention.key == target_key:
                    mention.key = node.key
        del nodes[target_key]
        merges.append({
            "basis": "in_text_acronym_definition",
            "note": f"'{node.acronym}' is defined as '{node.expansion or node.canonical}' in {source_id}; "
                    f"the acronym and the expansion are one object inside that paper",
            "sources": [source_id],
            "left": {"source_id": source_id, "name": node.canonical, "type": node.etype},
            "right": {"source_id": source_id, "name": target.canonical, "type": target.etype},
            "evidence": [],
        })
        node.confidence = max(node.confidence, 0.9)
    return merges


def extract(sources: list, uncertainties: list[dict]) -> dict:
    nodes: dict[str, Node] = {}
    edges: dict[tuple[str, str, str], dict] = {}
    candidates: list[dict] = []
    observations: list[dict] = []
    paragraph_counts: dict[str, int] = {}
    para_mentions: dict[int, list[Mention]] = {}

    # pass 1: count phrase candidates so a context-typed phrase must recur to become a node
    phrase_counts: dict[str, int] = {}
    for source in sources:
        for para in source.paragraphs:
            for _, pattern in CONTEXT_PATTERNS:
                for m in pattern.finditer(para.norm):
                    ref = norm_key(m.group(1))
                    if ref:
                        phrase_counts[ref] = phrase_counts.get(ref, 0) + 1

    # pass 2: mentions only (relations are built after the intra-source canonicalisation)
    for source in sources:
        paragraph_counts[source.source_id] = len(source.paragraphs)
        for para in source.paragraphs:
            local = _dedupe_overlaps(_mentions_for_paragraph(para, nodes))
            kept: list[Mention] = []
            for mention in local:
                if mention.basis == "context_typed":
                    if phrase_counts.get(norm_key(mention.surface), 0) < 2:
                        continue
                    _add(nodes, mention.surface, mention.etype, para, mention.start, mention.end,
                         "context_typed", 0.62)
                kept.append(mention)
            para_mentions[id(para)] = kept

    intra_merges = _merge_intra_source(nodes, para_mentions)

    # pass 3: relations and metric observations over canonicalised mentions
    for source in sources:
        for para in source.paragraphs:
            local = para_mentions.get(id(para), [])
            if len(local) >= 2:
                _relations_for_paragraph(para, local, nodes, edges, candidates)
            observations.extend(_observations(para, local, nodes))

    # conclusions become nodes first: the authors' own summary statements, one per sentence
    for source in sources:
        for para in source.paragraphs:
            for sent_start, sent_end in sentences(para):
                sent = para.norm[sent_start:sent_end]
                if len(sent) < 40 or not CONCLUSION.search(sent):
                    continue
                if not re.search(r"\d|\b(?:higher|lower|better|worse|increas|decreas|reduc|improv)", sent, re.I):
                    continue
                ref = "conclusion " + norm_key(sent)[:90]
                key = f"{source.source_id}\x00{ref}"
                node = nodes.get(key)
                if node is None:
                    node = Node(key=key, etype="conclusion", canonical=sent[:200], ref=ref,
                                confidence=0.75, conclusion_text=para.verbatim(sent_start, sent_end))
                    nodes[key] = node
                note = Mention(key=key, surface=sent[:80], etype="conclusion", start=sent_start,
                               end=sent_end, para=para, basis="conclusion_statement", confidence=0.75)
                node.add_mention(note)
                para_mentions.setdefault(id(para), []).append(note)

    # pass 4: a conclusion statement is linked to the objects it talks about, so the
    # `conclusion` nodes are not orphans and every claim keeps its own sentence as evidence
    for source in sources:
        for para in source.paragraphs:
            local = para_mentions.get(id(para), [])
            for mention in local:
                node = nodes.get(mention.key)
                if not node or node.etype != "conclusion":
                    continue
                for other in local:
                    if other.key == mention.key:
                        continue
                    target = nodes.get(other.key)
                    if not target or target.etype == "conclusion":
                        continue
                    if not (mention.start <= other.start < mention.end):
                        continue
                    key = (mention.key, "concludes_about", other.key)
                    if key in edges:
                        continue
                    evidence = _evidence(para, mention.start, mention.end, "direct")
                    edges[key] = {
                        "type": "concludes_about",
                        "subject_key": mention.key,
                        "object_key": other.key,
                        "direction": "subject_to_object",
                        "direction_rule": "the conclusion sentence contains the object",
                        "polarity": "positive",
                        "stance": "author_claim",
                        "evidence_strength": "direct",
                        "conditions": [],
                        "evidence": [evidence],
                        "confidence": 0.7,
                    }

    # ---- observations -> within-source numeric disagreement (same context, different number) ----
    by_metric: dict[str, list[dict]] = {}
    for obs in observations:
        by_metric.setdefault(obs["metric_key"], []).append(obs)
    value_conflicts: list[dict] = []
    for metric_key, obs_list in by_metric.items():
        if metric_key not in nodes:
            continue
        per_source: dict[str, list[dict]] = {}
        for obs in obs_list:
            per_source.setdefault(obs["source_id"], []).append(obs)
        for src, entries in per_source.items():
            if len({e["value_num"] for e in entries}) < 2:
                continue
            flagged: list[tuple[dict, dict]] = []
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    a, b = entries[i], entries[j]
                    if a["value_num"] == b["value_num"] or a["paragraph_id"] == b["paragraph_id"]:
                        continue
                    if _context_overlap(a, b) < 0.6:
                        continue
                    flagged.append((a, b))
            if not flagged:
                continue
            values = []
            seen = set()
            for pair in flagged:
                for entry in pair:
                    key = (entry["value_num"], entry["paragraph_id"])
                    if key in seen:
                        continue
                    seen.add(key)
                    values.append({"value": entry["value_raw"], "paragraph_id": entry["paragraph_id"],
                                   "section": entry["section"], "quote": entry["quote"][:300],
                                   "locator": entry["locator"]})
            value_conflicts.append({
                "id": f"CF{len(value_conflicts) + 1:03d}",
                "kind": "numeric_disagreement_within_source",
                "metric": nodes[metric_key].canonical,
                "metric_key": metric_key,
                "source_id": src,
                "values": values,
                "context_overlap": round(_context_overlap(flagged[0][0], flagged[0][1]), 2),
                "resolution": "kept_separate",
                "note": "same metric reported with different values in near-identical sentences of one paper; "
                        "both kept with their own paragraph ids, no value preferred or averaged",
            })
    if value_conflicts:
        uncertainties.append({
            "id": "U-numeric",
            "kind": "numeric_disagreement",
            "count": len(value_conflicts),
            "detail": "同一指标在同一篇论文的不同位置给出不同数值；已逐条保留，未取平均、未择优",
            "items": [c["id"] for c in value_conflicts],
        })

    if candidates:
        uncertainties.append({
            "id": "U-comention",
            "kind": "co_mention_not_evidence",
            "count": len(candidates),
            "detail": "同一句中两个对象共现但没有显式关系动词；未建边，只记为候选（题面要求共现不等于证据）",
        })

    dropped = []
    for key, node in list(nodes.items()):
        if not node.mentions:
            dropped.append({"key": key, "reason": "no mention after dedupe"})
            del nodes[key]

    return {
        "nodes": nodes,
        "edges": edges,
        "candidates": candidates,
        "observations": observations,
        "value_conflicts": value_conflicts,
        "intra_source_merges": intra_merges,
        "dropped": dropped,
        "paragraph_counts": paragraph_counts,
    }
