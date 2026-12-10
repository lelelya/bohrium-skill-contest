# -*- coding: utf-8 -*-
"""ngrammar — turn indexed paper text into candidate research assertions.

The engine is deliberately conservative: everything it emits is a *slice* of the
source text (a clause), so an assertion can always be traced back character by
character.  Semantic refinement is the model's job (see SKILL.md step 3); this
module produces the drafts plus every check that can be decided mechanically.

Pipeline
  select_focus_blocks()  -> which paragraphs carry the paper's claims
  extract_candidates()   -> clause-level claims with draft subject/relation/object
  finalise_candidate()   -> evidence binding, checks, dedupe keys
  quality_checks()       -> the labels a reviewer can recompute
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter

DEFAULT_VOCAB = {
    "version": "1.0",
    "relations": [
        {"type": "outperforms", "triggers": ["outperforms?", "outperforming", "outperformed", "surpass(?:es|ed|ing)?",
                                            "exceed(?:s|ed|ing)?", "beats?", "beat ", "better than", "superior to"],
         "subject_role": "method", "object_role": "baseline"},
        {"type": "improves", "triggers": ["improv(?:e|es|ed|ing|ement)", "enhanc(?:e|es|ed|ing)",
                                          "boost(?:s|ed|ing)?", "elevat(?:e|es|ed|ing)", "gain(?:s|ed)?",
                                          "higher", "greater"], "subject_role": "method", "object_role": "metric"},
        {"type": "reduces", "triggers": ["reduc(?:e|es|ed|ing|tion)", "decreas(?:e|es|ed|ing)", "lower(?:s|ed|ing)?",
                                         "cut(?:s)?", "drop(?:s|ped)?", "mitigat(?:e|es|ed|ing)", "fewer"],
         "subject_role": "method", "object_role": "metric"},
        {"type": "achieves", "triggers": ["achiev(?:e|es|ed|ing)", "attain(?:s|ed)?", "reach(?:es|ed)?", "obtain(?:s|ed)?",
                                          "yield(?:s|ed)?", "report(?:s|ed)?", "scores?"],
         "subject_role": "method", "object_role": "metric"},
        {"type": "uses", "triggers": ["us(?:e|es|ed|ing)", "utilis(?:e|es|ed)", "utiliz(?:e|es|ed)",
                                      "leverage(?:s|d)?", "emplo(?:y|ys|yed)", "adopt(?:s|ed)?",
                                      "appl(?:y|ies|ied)", "based on", "rel(?:y|ies|ied) on", "built on"],
         "subject_role": "method", "object_role": "component"},
        {"type": "measures", "triggers": ["measur(?:e|es|ed|ing)", "evaluat(?:e|es|ed|ing)", "quantif(?:y|ies|ied)",
                                          "assess(?:es|ed)?", "report(?:s|ed)? on"], "subject_role": "study",
         "object_role": "metric"},
        {"type": "causes", "triggers": ["caus(?:e|es|ed|ing)", "leads? to", "led to", "result(?:s|ed)? in",
                                        "induc(?:e|es|ed)", "attribut(?:e|es|ed) to", "due to", "because of"],
         "subject_role": "factor", "object_role": "outcome"},
        {"type": "correlates_with", "triggers": ["correlat(?:e|es|ed|ing)", "associat(?:e|es|ed|ing) with",
                                                 "related to", "relat(?:e|es|ed) to", "co-var"],
         "subject_role": "variable", "object_role": "variable"},
        {"type": "requires", "triggers": ["requir(?:e|es|ed|ing)", "depend(?:s|ed|ing)? on", "needs?",
                                          "necessitat(?:e|es|ed)"], "subject_role": "method", "object_role": "condition"},
        {"type": "generalizes_to", "triggers": ["generaliz(?:e|es|ed|ing) to", "transfer(?:s|red)? to",
                                                "extend(?:s|ed)? to", "carries over"], "subject_role": "method",
         "object_role": "setting"},
        {"type": "supports", "triggers": ["support(?:s|ed)?", "consistent with", "in line with", "agree(?:s|d)? with",
                                          "confirm(?:s|ed)?"], "subject_role": "evidence", "object_role": "hypothesis"},
        {"type": "contradicts", "triggers": ["contradict(?:s|ed)?", "conflict(?:s|ed)? with", "inconsistent with",
                                             "fails? to", "cannot", "unlike", "is at odds with"],
         "subject_role": "evidence", "object_role": "hypothesis"},
        {"type": "shows", "triggers": ["show(?:s|ed|n)?", "demonstrat(?:e|es|ed)", "find(?:s|ings?)?",
                                       "observ(?:e|es|ed)", "reveal(?:s|ed)?", "indicat(?:e|es|ed)",
                                       "suggest(?:s|ed)?"], "subject_role": "study", "object_role": "finding"},
    ],
    "entity_types": ["method", "model", "baseline", "dataset", "metric", "task", "population", "material",
                     "software", "hyperparameter", "component", "finding", "hypothesis", "variable", "study",
                     "condition", "outcome", "unknown"],
    "qualifier_keys": ["dataset", "task", "metric", "value", "unit", "condition", "scope", "population",
                       "model_size", "hedge", "magnitude", "train_setting"],
    "evidence_types": ["direct", "indirect", "caption", "table"],
    "minimality_levels": ["clause", "sentence", "adjacent_sentence"],
    "modality": ["fact", "hedged", "proposal", "hypothesis"],
    "polarity": ["positive", "negative", "neutral"],
    "check_codes": {
        "claim_too_wide": "claim asserts more than the evidence span states (universal quantifier or no scope)",
        "multi_claim": "clause still contains more than one checkable proposition",
        "subject_ambiguous": "subject is a bare pronoun or the reporting 'we'",
        "sro_incomplete": "subject or object could not be drafted from the text",
        "direction_unverified": "relation direction could not be confirmed from surface order / voice",
        "numeric_not_in_evidence": "a number in the claim does not occur in the evidence quote",
        "claim_paraphrased": "claim text is not a verbatim slice of the evidence block",
        "modality_shift": "the source hedges the claim but the assertion states it as fact",
        "evidence_indirect": "evidence supports the claim only through inference, not directly",
        "evidence_from_caption": "evidence comes from a figure/table caption, not from reported data",
        "evidence_in_table": "evidence comes from a table block; numeric content may be mangled",
        "source_metadata_incomplete": "one or more source metadata fields could not be extracted",
        "focus_scope_assumed": "the case did not name paragraphs, so focus paragraphs were selected by rule",
    },
    "verification_status": ["verified", "partially_verified", "unverified"],
}

HEDGE_RE = re.compile(r"\b(may|might|could|would|appears?|appear to|seems?|suggests?|suggesting|likely|"
                      r"indicat(?:e|es|ed|ing)|probably|possibly|potentially|tend(?:s|ed)? to|presumably|"
                      r"we hypothesi[sz]e)\b", re.I)
UNIVERSAL_RE = re.compile(r"\b(all|every|always|never|any|none|no|entire|completely|guarantee[sd]?)\b", re.I)
FIRST_PERSON_RE = re.compile(r"^\s*(we|our|us)\b", re.I)
PRONOUN_SUBJECT_RE = re.compile(r"^\s*(it|this|these|those|they|their|its|he|she|such)\b", re.I)
NEGATIVE_RE = re.compile(r"\b(not|no|never|cannot|can't|fails? to|without|unable)\b", re.I)
NUMBER_RE = re.compile(r"[+\-−–]?\d+(?:[.,]\d+)*\s*%?")
NOT_CLAIM_RE = re.compile(
    r"(see (?:section|appendix|figure|table)|in this section|the rest of (?:this|the) paper|"
    r"we (?:refer|denote|leave|omit|organi[sz]e|describe the)|is defined as|are defined as|"
    r"^let |^where |^figure \d|^table \d|the reader|for (?:more )?details|"
    r"as (?:shown|described) in (?:figure|table|section)|equation \d|eq\. ?\d)",
    re.I,
)
CLAIM_MARKERS = [
    ("we_report", re.compile(r"\bwe (?:show|find|found|demonstrate|observe|report|propose|introduce|present|"
                             r"achieve|obtain|use|train|evaluate)\b", re.I), 3.0),
    ("comparison", re.compile(r"\b(outperform\w*|surpass\w*|better than|worse than|compared (?:to|with)|"
                              r"than (?:the|all|previous|prior|baseline)|state-of-the-art|sota)\b", re.I), 3.0),
    ("improvement", re.compile(r"\b(improve\w*|reduc\w*|increas\w*|decreas\w*|enhanc\w*|boost\w*|"
                               r"lower|higher|faster|slower|gain\w*|speedup|speed-up)\b", re.I), 2.5),
    ("achievement", re.compile(r"\b(achiev\w*|obtain\w*|reach\w*|yield\w*|attain\w*|report\w*)\b", re.I), 1.5),
    ("metric_name", re.compile(r"\b(bleu|accuracy|f1|precision|recall|auc|rmse|mae|perplexity|wer|cer|"
                               r"error rate|loss|throughput|latency|memory|score)\b", re.I), 2.0),
    ("statistics", re.compile(r"\b(p\s*[<=>]\s*0?\.\d+|95%\s*ci|confidence interval|significant\w*|"
                              r"standard deviation|\+/-|±)\b", re.I), 2.5),
    ("evidence_link", re.compile(r"\b((?:figure|fig\.?|table|tab\.?)\s*\d+|appendix\s+[a-z]\d*)\b", re.I), 0.5),
    ("causal", re.compile(r"\b(because|due to|leads? to|results? in|caused by|attribut\w* (?:to|by)|"
                          r"as a result|thereby|thus|therefore|hence)\b", re.I), 1.5),
    ("association", re.compile(r"\b(correlat\w*|associat\w* with|related to|consistent with|in line with)\b", re.I), 1.5),
    ("assertion_verb", re.compile(r"\b(demonstrat\w*|indicat\w*|suggest\w*|reveal\w*|show\w*|find\w*)\b", re.I), 1.0),
]
FOCUS_PRIORITY = {
    "results": 0, "analysis": 1, "conclusion": 2, "abstract": 3, "discussion": 4,
    "experiment": 5, "limitations": 6, "introduction": 7, "method": 8, "background": 9,
    "related_work": 10, "appendix": 11, "front_matter": 12, "references": 99,
}
# how much a section's paragraphs are worth relative to each other when the budget is split
FOCUS_WEIGHTS = {
    "results": 5.0, "analysis": 5.0, "experiment": 4.0, "conclusion": 3.5, "abstract": 3.0,
    "discussion": 2.5, "limitations": 2.0, "introduction": 1.5, "method": 1.0,
    "background": 1.0, "related_work": 1.0, "appendix": 1.0, "unspecified": 1.5,
}
# headline sections always get a slot when they exist
FOCUS_MINIMUMS = {"results": 4, "abstract": 2, "conclusion": 2}
FOCUS_CAP_SHARE = 0.45
EXCLUDED_CATEGORIES = {"references"}
CLAUSE_BOUNDARY_RE = re.compile(
    r"(?:;\s+|:\s+|,\s+(?:and|but|while|whereas|which|who|thus|therefore|hence|so that|because|although|"
    r"though|however|yet|meaning|indicating|suggesting|showing)\s+|,\s+(?=[a-z]+ing\b)|—|–(?=\s))",
    re.I,
)
CLAUSE_MIN_WORDS = 5
CLAUSE_MAX_WORDS = 32
PARTICIPLE_START_RE = re.compile(
    r"^\s*(?:[a-z]+ing\b|compared\b|based\b|including\b|using\b|given\b|derived\b|leading\b|"
    r"resulting\b|thereby\b|while\b|whereas\b)",
)
ADJUNCT_START_RE = re.compile(
    r"^\s*(?:given|controlling|using|based\s+on|compared\s+(?:to|with)|according\s+to|depending\s+on|"
    r"following|including|excluding|after|before|during|with\s+respect\s+to|in\s+terms\s+of)\b",
    re.I,
)
FINITE_VERB_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|has|have|had|does|do|did|can|could|may|might|will|would|should|must|"
    r"remains?|appears?|seems?|becomes?|shows?|found|find|propose[sd]?|proposing|present[sd]?|introduce[sd]?|"
    r"describ\w*|discuss\w*|train\w*|evaluat\w*|compar\w*|test\w*|appl(?:y|ies|ied)|comput\w*|defin\w*|"
    r"consider\w*|expect\w*|assum\w*|predict\w*|perform\w*|contain\w*|includ\w*|provid\w*|offer\w*|"
    r"allow\w*|enabl\w*|requir\w*|report\w*|achiev\w*|obtain\w*|improv\w*|reduc\w*|increas\w*|decreas\w*|"
    r"outperform\w*|surpass\w*|uses?|used|using|correlat\w*|indicat\w*|suggest\w*|demonstrat\w*|"
    r"measur\w*|leads?|led|establish\w*|generaliz\w*|transfer\w*|depend\w*|support\w*|confirm\w*|"
    r"connect\w*|extend\w*|optimiz\w*|initialize[sd]?|prevent\w*|mitigat\w*|suffer\w*|benefit\w*)\b",
    re.I,
)
VERB_OBJECT_RE = re.compile(
    r"\b\w{3,}(?:ed|es|s|ing)\s+(?:the|a|an|this|that|these|those|its|their|our|my|his|her|all|both|not)\b",
    re.I,
)
SUBJECT_EVENT_RE = re.compile(
    r"\b(?:results?|models?|experiments?|methods?|systems?|approaches?|networks?|training|evaluation|"
    r"analysis|performance|accuracy|quality|output|data)\b",
    re.I,
)
PREP_TASK_LEAD_RE = re.compile(
    r"^\s*(?:in|on|for|under|with|across|during|among|over|at)\s+(?:the\s+)?"
    r"(?:(?:former|latter|other|same|previous|first|second|third|base|big)\s+)?"
    r"(?:task|tasks|setting|settings|experiments?|runs?|datasets?|case|benchmark|both|all)\s+(?=\S)",
    re.I,
)
ADVERB_LEAD_RE = re.compile(r"^\s*(?:even|only|just|indeed|especially|particularly|also|still|now)\s+", re.I)
SUBJECT_START_RE = re.compile(
    r"^\s*(?:the|this|these|those|that|a|an|our|we|it|they|their|its|his|her|all|each|both|"
    r"most|some|many|few|one|two|three|four|five|six|seven|eight|nine|ten|[A-Z]|\d)",
)
SCOPE_ADJUNCT_RE = re.compile(
    r"^\s*(?:on|for|in|under|with|without|at|during|among|across|over|after|before|when|while|"
    r"by|using|compared (?:to|with))\b[^,;]{3,90},\s*",
    re.I,
)
VERB_HINT_RE = re.compile(
    r"\b(is|are|was|were|be|been|being|has|have|had|do|does|did|can|could|may|might|will|would|should|"
    r"\w+s|\w+ed|improv\w*|reduc\w*|increas\w*|achiev\w*|outperform\w*|use\w*|show\w*|find\w*|"
    r"demonstrat\w*|report\w*|obtain\w*|measur\w*|evaluat\w*|correlat\w*|associat\w*|lead\w*)\b",
    re.I,
)
DATASET_HINTS = re.compile(
    r"\b(wmt|squad|glue|imagenet|cifar|mnist|coco|wikitext|ptb|penn treebank|wsj|conll|sst|imdb|"
    r"ms ?marco|nq|natural questions|librispeech|aishell|kitti|voc|cub|dataset|corpus|benchmark)\b",
    re.I,
)
METRIC_HINTS = re.compile(
    r"\b(bleu|accuracy|f1|precision|recall|auc|roc|rmse|mae|mse|perplexity|wer|cer|map|iou|"
    r"error rate|loss|throughput|latency|memory|time|speed|score)\b", re.I,
)
SCOPE_HINTS = re.compile(
    r"\b(on|for|in|with|without|under|after|before|when|while|during|among|across|within|"
    r"compared (?:to|with)|instead of)\b", re.I,
)


def _load_vocab(path: str | None) -> dict:
    if not path:
        return json.loads(json.dumps(DEFAULT_VOCAB))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return json.loads(json.dumps(DEFAULT_VOCAB))
    if not isinstance(data, dict) or "relations" not in data:
        return json.loads(json.dumps(DEFAULT_VOCAB))
    merged = json.loads(json.dumps(DEFAULT_VOCAB))
    merged.update({k: v for k, v in data.items() if k in merged})
    return merged


def _compile_relations(vocab: dict) -> list[dict]:
    compiled = []
    for entry in vocab.get("relations", []):
        triggers = entry.get("triggers") or []
        if not triggers:
            continue
        pattern = re.compile(r"\b(?:" + "|".join(triggers) + r")\b", re.I)
        compiled.append({"type": entry["type"], "re": pattern,
                         "subject_role": entry.get("subject_role", "unknown"),
                         "object_role": entry.get("object_role", "unknown")})
    # longer surface forms win: "better than" before "better"
    return compiled


def norm_numbers(text: str) -> list[str]:
    out = []
    for match in NUMBER_RE.finditer(text or ""):
        token = match.group(0).replace(" ", "").replace(",", ".").replace("−", "-").replace("–", "-")
        out.append(token)
    return out


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z\-']+", text or "")


# --------------------------------------------------------------------------- #
# 1. focus paragraphs
# --------------------------------------------------------------------------- #
def allocate_focus_slots(available: dict, budget: int) -> dict:
    """Split a paragraph budget across sections instead of capping every section at 6.

    The old fixed cap hid a paper's later ablation / comparison paragraphs: with 20 eligible
    Results paragraphs only six were ever read, so the ablation table and the Berkeley-Parser
    comparison never became assertions.  This allocator gives headline sections a minimum,
    then splits the rest by `weight * available` with a single-section cap.
    """
    alloc: dict[str, int] = {}
    remaining = max(0, int(budget))
    for category, minimum in FOCUS_MINIMUMS.items():
        if available.get(category) and remaining > 0:
            take = min(minimum, available[category], remaining)
            alloc[category] = take
            remaining -= take
    categories = [c for c in available if available[c] > alloc.get(c, 0)]
    if not categories or remaining <= 0:
        return alloc
    raw = {c: FOCUS_WEIGHTS.get(c, 1.0) * available[c] for c in categories}
    total_raw = sum(raw.values()) or 1.0
    cap = max(2, math.ceil(budget * FOCUS_CAP_SHARE))
    for _ in range(remaining):
        best, best_score = None, -1e-9
        for category in categories:
            current = alloc.get(category, 0)
            if current >= min(available[category], cap):
                continue
            score = raw[category] / total_raw * budget - current
            if score > best_score:
                best, best_score = category, score
        if best is None:
            break
        alloc[best] = alloc.get(best, 0) + 1
    return alloc


def select_focus_blocks(doc: dict, case: dict, max_paragraphs: int = 24) -> tuple[list[dict], list[str]]:
    """Pick the paragraphs whose content carries claims; record why."""
    notes: list[str] = []
    scope_terms = _scope_terms(case)
    blocks = [b for b in doc["blocks"]
              if b["kind"] in ("body", "caption", "table")
              and b["section_category"] not in EXCLUDED_CATEGORIES
              and b["section_category"] != "front_matter"
              and len(b.get("sentences") or []) >= 1
              and len(b["text"]) >= 60]
    if not blocks:
        notes.append("no claim-bearing blocks found in the extracted text")
        return [], notes

    def density(block: dict) -> float:
        sentences = block.get("sentences") or []
        if not sentences:
            return 0.0
        hits = 0.0
        for sentence in sentences:
            _, reasons = score_clause(sentence["text"], sentence["text"], {})
            hits += len([r for r in reasons if r not in ("not_a_claim", "long")])
        return hits / max(1, len(sentences))

    def scope_match(block: dict) -> bool:
        if not scope_terms:
            return False
        haystack = (block["text"] + " " + block["section"]).lower()
        return any(term in haystack for term in scope_terms)

    scoped = [b for b in blocks if scope_match(b)] if scope_terms else []
    if scoped:
        notes.append(f"case scope terms matched {len(scoped)} paragraph(s): {', '.join(sorted(scope_terms))[:200]}")
        candidates = scoped
    else:
        if scope_terms:
            notes.append("case scope terms matched no paragraph; fell back to section-priority selection")
        notes.append("focus paragraphs selected by section tier then claim-marker density")
        candidates = blocks

    def rank(block: dict) -> tuple[int, float, int]:
        return (FOCUS_PRIORITY.get(block["section_category"], 20), -density(block), block["block_id"])

    ordered = sorted(candidates, key=rank)
    if scoped:
        # an explicit scope is already the selection: take the best-ranked ones up to the budget
        selected = ordered[:max_paragraphs]
        notes.append(f"focus paragraphs limited to the case scope ({len(selected)} of {len(ordered)})")
        selected.sort(key=lambda b: b["block_id"])
        return selected, notes
    available: Counter = Counter(block["section_category"] for block in ordered)
    allocation = allocate_focus_slots(dict(available), max_paragraphs)
    notes.append("focus allocation by section: " + ", ".join(
        f"{category}={count}" for category, count in sorted(allocation.items())))
    selected = []
    taken: Counter = Counter()
    for block in ordered:
        category = block["section_category"]
        if taken[category] >= allocation.get(category, 0):
            continue
        taken[category] += 1
        selected.append(block)
    selected.sort(key=lambda b: b["block_id"])
    return selected, notes


def _scope_terms(case: dict) -> list[str]:
    if not isinstance(case, dict):
        return []
    terms: list[str] = []
    for key in ("scope", "section", "sections", "section_name", "focus", "focus_section",
                "paragraphs", "paragraph", "target", "question", "focus_terms"):
        value = case.get(key)
        if isinstance(value, str):
            for chunk in re.split(r"[,;/]| and ", value):
                chunk = chunk.strip().lower()
                if 3 <= len(chunk) <= 40:
                    terms.append(chunk)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str) and 3 <= len(item) <= 40:
                    terms.append(item.strip().lower())
    return list(dict.fromkeys(terms))


# --------------------------------------------------------------------------- #
# 2. clause splitting
# --------------------------------------------------------------------------- #
def split_clauses(text: str) -> list[tuple[int, int, str]]:
    """Split a sentence into verbatim clause spans at safe boundaries."""
    pieces: list[tuple[int, int]] = []
    start = 0
    for match in CLAUSE_BOUNDARY_RE.finditer(text):
        if match.start() <= start:
            continue
        pieces.append((start, match.start()))
        start = match.end()
    pieces.append((start, len(text)))
    out: list[tuple[int, int, str]] = []
    for s, e in pieces:
        raw = text[s:e]
        stripped = raw.strip(" \t,;:.—–-")
        if not stripped:
            continue
        lead = raw.index(stripped)
        cs, ce = s + lead, s + lead + len(stripped)
        piece = text[cs:ce]
        word_count = len(piece.split())
        if word_count < CLAUSE_MIN_WORDS or word_count > CLAUSE_MAX_WORDS:
            continue
        if not VERB_HINT_RE.search(piece):
            continue
        out.append((cs, ce, piece))
    return out


# --------------------------------------------------------------------------- #
# 3. claim scoring + SRO drafting
# --------------------------------------------------------------------------- #
def score_clause(sentence: str, clause: str, vocab: dict) -> tuple[float, list[str]]:
    score = 0.0
    reasons: list[str] = []
    for name, pattern, weight in CLAIM_MARKERS:
        if pattern.search(clause) or (name in ("metric_name", "statistics") and pattern.search(sentence)):
            score += weight
            reasons.append(name)
    numbers = norm_numbers(clause)
    if numbers:
        score += min(2.0, 0.7 * len(numbers))
        reasons.append("numeric")
    if HEDGE_RE.search(clause):
        score += 0.5
        reasons.append("hedged")
    if NEGATIVE_RE.search(clause):
        score += 0.5
        reasons.append("negative")
    if NOT_CLAIM_RE.search(clause):
        score -= 4.0
        reasons.append("not_a_claim")
    if len(clause.split()) > 32:
        score -= 1.0
        reasons.append("long")
    if clause.strip().endswith("?"):
        score -= 3.0
    return round(score, 3), reasons


TRIM_LEAD_RE = re.compile(
    r"^\s*(?:(?:however|moreover|furthermore|therefore|thus|hence|also|finally|first|second|third|"
    r"in addition|in particular|for example|for instance|overall|similarly|consequently|"
    r"nevertheless|nonetheless|importantly|notably|interestingly|specifically|additionally|"
    r"conversely|alternatively|meanwhile|accordingly|besides|indeed|in contrast|by contrast|"
    r"as a result|on the other hand)\s*,\s*)+",
    re.I,
)
TRAILING_COPULA_RE = re.compile(r"\s+\b(?:is|are|was|were|be|been|being|has|have|had|does|do|did)\s*$", re.I)


def _clean_subject(text: str) -> str:
    subject = TRIM_LEAD_RE.sub("", text).strip(" ,;:.—–-")
    subject = ADVERB_LEAD_RE.sub("", subject)
    subject = PREP_TASK_LEAD_RE.sub("", subject).strip(" ,;:.—–-")
    subject = re.sub(r"^(?:that|which|where|and|but)\s+", "", subject, flags=re.I)
    subject = TRAILING_COPULA_RE.sub("", subject).strip(" ,;:.—–-")
    return subject


def _clean_object(text: str) -> str:
    obj = text.strip(" ,;:.—–-")
    obj = re.split(r";|,\s+(?:and|but|while|whereas)\b", obj, maxsplit=1)[0].strip(" ,;:.")
    return obj


def _entity_type_for(text: str, role: str, vocab: dict) -> tuple[str, str]:
    """Return (type, source) using a small lexicon; never guesses silently."""
    low = (text or "").lower()
    allowed = set(vocab.get("entity_types") or [])
    if not low:
        return "unknown", "empty"
    if DATASET_HINTS.search(low) and "dataset" in allowed:
        return "dataset", "lexicon:dataset_hint"
    if METRIC_HINTS.search(low) and "metric" in allowed:
        return "metric", "lexicon:metric_hint"
    if role in allowed and role != "unknown":
        return role, "vocab:relation_role"
    return "unknown", "unknown"


class RelationMatcher:
    def __init__(self, vocab: dict):
        self.entries = _compile_relations(vocab)

    @staticmethod
    def _guarded(surface: str, left: str) -> bool:
        """'our results in Table 4' is a noun phrase, not the verb 'results in'."""
        if re.fullmatch(r"results? in", surface, re.I):
            if re.search(r"\b(our|the|these|those|its|their|my|your|present|reported|main)\s+$", left, re.I):
                return False
        if re.fullmatch(r"shows?", surface, re.I) and re.search(r"\b(figure|table|fig\.?)\s*\d*\s*$", left, re.I):
            return False
        return True

    def find(self, clause: str) -> tuple[dict | None, re.Match | None]:
        best: tuple[dict | None, re.Match | None] = (None, None)
        best_len = -1
        for entry in self.entries:
            for match in entry["re"].finditer(clause):
                if not self._guarded(match.group(0), clause[: match.start()]):
                    continue
                span_len = match.end() - match.start()
                if span_len > best_len:
                    best, best_len = (entry, match), span_len
        return best


def _strip_scope_adjunct(text: str) -> tuple[str, str | None]:
    """'On the WMT task, the model improves X' -> ('the model improves X', 'On the WMT task')"""
    match = SCOPE_ADJUNCT_RE.match(text)
    if not match:
        return text, None
    rest = text[match.end():].strip()
    if len(_words(rest)) < 4:
        return text, None
    return rest, match.group(0).strip(" ,;")


REPORTING_WE_RE = re.compile(r"^\s*(?:here\s+)?(?:we|we also|we further|we then)\s*$", re.I)


def _normalise_subject(subject: str) -> tuple[str, dict | None]:
    """'we' is the authors' study, not a research entity; say so instead of guessing."""
    if subject and REPORTING_WE_RE.match(subject):
        return "this study", {"from": subject, "rule": "first_person_reporting",
                              "note": "'we' denotes the authors' own study in a research paper"}
    return subject, None


def draft_sro(clause: str, matcher: RelationMatcher, vocab: dict) -> dict:
    working, scope_prefix = _strip_scope_adjunct(clause)
    entry, match = matcher.find(working)
    if not entry or not match:
        subject, norm = _normalise_subject(_clean_subject(working))
        return {
            "subject": subject or None,
            "subject_type": _entity_type_for(subject or "", "unknown", vocab)[0],
            "relation": "asserts",
            "relation_surface": None,
            "object": None,
            "voice": "active",
            "scope_prefix": scope_prefix,
            "subject_normalisation": norm,
            "direction_basis": "no relation trigger matched; treated as a plain assertion",
        }
    left = working[: match.start()]
    right = working[match.end():]
    surface = working[match.start():match.end()]
    subject = _clean_subject(left)
    obj = _clean_object(right)
    voice = "active"
    direction_basis = "surface order: subject precedes the relation trigger"
    aux_before = re.search(r"\b(?:is|are|was|were|be|been|being|gets?|got)\s*$", left, re.I)
    by_phrase = re.match(r"\s*by\s+(.+)", right, re.I) if surface.lower().endswith("ed") and aux_before else None
    if by_phrase:
        agent = _clean_subject(by_phrase.group(1))
        patient = _clean_subject(left[: aux_before.start()]) if aux_before else subject
        voice = "passive"
        subject, obj = (agent or subject), (patient or obj)
        direction_basis = "passive voice detected: agent moved to subject, patient to object"
    subject, norm = _normalise_subject(subject)
    if not subject or len(_words(subject)) == 0:
        subject = None
        direction_basis = "no subject phrase before the relation trigger"
    stype, ssrc = _entity_type_for(subject or "", entry.get("subject_role", "unknown"), vocab)
    otype, osrc = _entity_type_for(obj or "", entry.get("object_role", "unknown"), vocab)
    return {
        "subject": subject,
        "subject_type": stype,
        "subject_type_source": ssrc,
        "relation": entry["type"],
        "relation_surface": surface,
        "object": obj or None,
        "object_type": otype,
        "object_type_source": osrc,
        "voice": voice,
        "scope_prefix": scope_prefix,
        "subject_normalisation": norm,
        "direction_basis": direction_basis,
    }


# --------------------------------------------------------------------------- #
# 4. qualifiers
# --------------------------------------------------------------------------- #
def extract_qualifiers(sentence: str, clause: str, scope_prefix: str | None = None) -> dict:
    qualifiers: dict = {}
    dataset = DATASET_HINTS.search(clause) or DATASET_HINTS.search(sentence)
    if dataset:
        qualifiers["dataset"] = _context_around(clause, dataset)
    metric = METRIC_HINTS.search(clause) or METRIC_HINTS.search(sentence)
    if metric:
        qualifiers["metric"] = metric.group(0)
    value = _pick_measurement(clause, metric)
    if value:
        qualifiers["value"] = value
        tail = clause[clause.find(value) + len(value):]
        unit = re.match(r"\s*(%|percent|BLEU|points?|days?|hours?|minutes?|seconds?|GPUs?|F1)",
                        tail, re.I)
        if unit:
            qualifiers["unit"] = unit.group(1)
    scope = scope_prefix or _scope_phrase(clause)
    if scope:
        qualifiers["scope"] = scope
    hedge = HEDGE_RE.search(clause)
    if hedge:
        qualifiers["hedge"] = hedge.group(0).lower()
    magnitude = re.search(r"\b(significantly|substantially|slightly|marginally|considerably|dramatically|"
                          r"by a (?:large|small) margin)\b", clause, re.I)
    if magnitude:
        qualifiers["magnitude"] = magnitude.group(0).lower()
    return qualifiers


YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
REF_CONTEXT_RE = re.compile(r"(?:table|tab\.?|figure|fig\.?|eq\.?|equation|section|sec\.?|appendix|algorithm|"
                            r"\[\s*|track|version|v)\s*$", re.I)


def _pick_measurement(clause: str, metric: re.Match | None) -> str | None:
    """Pick the reported measurement, not a year, a table/figure number or a citation."""
    matches = list(NUMBER_RE.finditer(clause))
    if not matches:
        return None
    anchor = metric.start() if metric else None
    best: tuple[float, str] | None = None
    for match in matches:
        token = match.group(0).strip()
        plain = token.replace(" ", "")
        if YEAR_RE.match(plain):
            continue
        left = clause[max(0, match.start() - 16): match.start()]
        right = clause[match.end(): match.end() + 2]
        if REF_CONTEXT_RE.search(left) or "/" in left[-2:] or right.startswith("/"):
            continue
        if left.rstrip().endswith("[") or right.startswith("]"):
            continue
        score = 0.0
        if "." in plain:
            score += 2.0
        if plain.endswith("%"):
            score += 2.0
        if anchor is not None:
            distance = abs(match.start() - anchor)
            score += max(0.0, 3.0 - distance / 20.0)
        if best is None or score > best[0]:
            best = (score, token)
    return best[1] if best else None


def _context_around(text: str, match: re.Match, width: int = 48) -> str:
    start = max(0, match.start() - width)
    end = min(len(text), match.end() + width)
    return text[start:end].strip(" ,;:")


def _scope_phrase(clause: str) -> str | None:
    match = re.search(
        r"\b(on|for|in|under|with|without|among|across|when|while|after|before)\s+"
        r"((?:the|a|an|all|both|this|these|our)\s+)?[A-Za-z0-9][\w\-]*(?:\s+[\w\-]+){0,5}",
        clause,
    )
    if not match:
        return None
    phrase = match.group(0).strip(" ,;:")
    return phrase if 2 <= len(phrase.split()) <= 8 else None


def detect_modality(sentence: str, clause: str) -> str:
    if re.search(r"\b(we hypothesi[sz]e|hypothesis|we conjecture)\b", clause, re.I):
        return "hypothesis"
    if re.search(r"\b(we plan|future work|will (?:explore|investigate)|should be (?:explored|studied))\b", clause, re.I):
        return "proposal"
    if HEDGE_RE.search(clause):
        return "hedged"
    return "fact"


def detect_polarity(clause: str) -> str:
    return "negative" if NEGATIVE_RE.search(clause) else "positive"


# --------------------------------------------------------------------------- #
# 5. quality checks
# --------------------------------------------------------------------------- #
def text_checks(claim: str, sro: dict, qualifiers: dict, sentence_text: str,
                governing_text: str | None = None) -> list[dict]:
    """Every check that depends only on the claim text (re-runnable after a rewrite).

    `governing_text` is the part of the sentence that syntactically governs the claim
    (from sentence start to the end of the claim).  Hedging outside that window belongs
    to another clause and must not be reported as a modality shift.
    """
    checks: list[dict] = []

    def add(code: str, severity: str, detail: str) -> None:
        checks.append({"code": code, "severity": severity, "detail": detail})

    if UNIVERSAL_RE.search(claim) and not qualifiers:
        add("claim_too_wide", "high", "universal wording with no scope qualifier")
    elif not qualifiers and not norm_numbers(claim) and len(_words(claim)) >= 13:
        add("claim_too_wide", "medium", "long general statement without scope, number or comparison")

    linkers = len(re.findall(r"\b(and|but|while|whereas|which|because|although)\b", claim, re.I))
    if linkers >= 2 and len(claim.split()) > 24:
        add("multi_claim", "medium", f"{linkers} clause linkers in a {len(claim.split())}-word claim")
    if re.match(r"^\s*(while|although|though|whereas|because|if|when|since)\b", claim, re.I) and \
            count_finite_verbs(claim) >= 2:
        add("multi_claim", "medium", "subordinate + main clause pair inside one assertion")
    if NEGATIVE_RE.search(claim):
        add("negative_claim", "low", "claim asserts an absence or a failure; keep the negation explicit")

    subject = (sro.get("subject") or "").strip()
    if not subject:
        add("subject_ambiguous", "high", "no subject phrase could be drafted")
    elif PRONOUN_SUBJECT_RE.fullmatch(subject) or FIRST_PERSON_RE.fullmatch(subject):
        add("subject_ambiguous", "high", f"subject {subject!r} is a bare pronoun / the reporting 'we'")
    if sro.get("voice") == "passive" and not re.search(r"\bby\b", claim, re.I):
        add("direction_unverified", "medium", "passive surface form without an explicit agent")
    window = governing_text if governing_text is not None else (sentence_text or "")
    if HEDGE_RE.search(window) and not HEDGE_RE.search(claim):
        add("modality_shift", "high", "source sentence is hedged but the claim is not")
    return checks


def governing_prefix(sentence_text: str, claim: str) -> str:
    """The clause context that governs `claim` (sentence start .. end of the claim)."""
    if not sentence_text:
        return ""
    index = sentence_text.find(claim)
    if index < 0:
        return sentence_text
    return sentence_text[: index + len(claim)]


def quality_checks(candidate: dict, sentence_rec: dict, block: dict, vocab: dict) -> list[dict]:
    claim = candidate["claim"]
    sro = candidate["sro"]
    evidence_text = sentence_rec["text"]
    checks = text_checks(claim, sro, candidate.get("qualifiers") or {}, evidence_text,
                         governing_prefix(evidence_text, claim))

    def add(code: str, severity: str, detail: str) -> None:
        checks.append({"code": code, "severity": severity, "detail": detail})

    if claim not in block["text"]:
        add("claim_paraphrased", "high", "claim is not a verbatim slice of the source block")
    if not sro.get("object"):
        add("sro_incomplete", "medium", "no object phrase could be drafted after the relation trigger")
    claim_numbers = set(norm_numbers(claim))
    evidence_numbers = set(norm_numbers(evidence_text))
    missing = sorted(n for n in claim_numbers if n not in evidence_numbers)
    if missing:
        add("numeric_not_in_evidence", "high", f"numbers not present in evidence: {missing}")
    if re.search(r"\b(suggest|indicat|may|might|appears? to)\w*\b", evidence_text, re.I) and \
            candidate["modality"] == "fact":
        add("evidence_indirect", "low", "evidence sentence uses reporting/hedging language")
    if block["kind"] == "caption":
        add("evidence_from_caption", "medium", "evidence is a figure/table caption; underlying data is not in text")
    if block["kind"] == "table":
        add("evidence_in_table", "medium", "evidence is a table block; numbers may be column-mangled")
    return checks


# --------------------------------------------------------------------------- #
# 6. candidate assembly
# --------------------------------------------------------------------------- #
def count_finite_verbs(text: str) -> int:
    hits = len(FINITE_VERB_RE.findall(text)) + len(VERB_OBJECT_RE.findall(text))
    return hits


NOUN_STOP = {
    "models", "results", "methods", "systems", "datasets", "tasks", "layers", "parameters",
    "examples", "features", "networks", "approaches", "experiments", "words", "tokens",
    "sentences", "images", "classes", "scores", "values", "samples", "cases", "studies",
    "baselines", "metrics", "tables", "figures", "sections", "papers", "works", "techniques",
    "components", "modules", "experts", "heads", "losses", "gains", "costs", "runs", "seeds",
    "settings", "conditions", "measurements", "observations", "claims", "assertions", "labels",
}
THIRD_PERSON_RE = re.compile(r"[A-Za-z]{3,}(?:s|es)")


def has_third_person_verb(clause: str) -> bool:
    """A plural-noun-looking token is not enough; skip the common noun endings."""
    tokens = [token.strip(".,;:()[]\"'") for token in clause.split()]
    if len(tokens) < 5:
        return False
    for index, token in enumerate(tokens[1:-1], start=1):
        if not THIRD_PERSON_RE.fullmatch(token):
            continue
        if token.lower() in NOUN_STOP:
            continue
        return True
    return False


def classify_clause(clause: str) -> str:
    """'finite' (own subject+verb), 'participle' (inherits the previous subject), 'fragment'."""
    stripped = clause.strip()
    if PARTICIPLE_START_RE.match(stripped):
        return "participle"
    if not SUBJECT_START_RE.match(stripped):
        return "fragment"
    if FINITE_VERB_RE.search(stripped) or VERB_OBJECT_RE.search(stripped):
        return "finite"
    if has_third_person_verb(stripped):
        return "finite"
    return "fragment"


CITATION_RE = re.compile(r"\[[^\]]{0,40}\]")


def measure_numbers(text: str) -> list[str]:
    """Reported numbers, ignoring citation brackets like [37]."""
    return norm_numbers(CITATION_RE.sub(" ", text or ""))


def extract_candidates(doc: dict, case: dict, vocab: dict | None = None,
                       max_paragraphs: int = 24, max_candidates: int = 64) -> dict:
    vocab = vocab or _load_vocab(None)
    matcher = RelationMatcher(vocab)
    focus_blocks, notes = select_focus_blocks(doc, case, max_paragraphs=max_paragraphs)
    sentence_index = doc.get("sentence_index") or {}

    candidates: list[dict] = []
    dropped: list[dict] = []
    for block in focus_blocks:
        for sentence in block.get("sentences") or []:
            sid = sentence["sid"]
            sentence_rec = sentence_index.get(sid)
            if not sentence_rec:
                continue
            clauses = split_clauses(sentence["text"])
            if not clauses:
                dropped.append({"sid": sid, "reason": "no usable clause in sentence", "text": sentence["text"][:160]})
                continue
            previous_subject: str | None = None
            previous_subject_type: str | None = None
            for (cs, ce, clause_text) in clauses:
                kind = classify_clause(clause_text)
                if kind == "fragment":
                    dropped.append({"sid": sid, "reason": "fragment clause without its own subject/verb",
                                    "text": clause_text[:160]})
                    continue
                score, reasons = score_clause(sentence["text"], clause_text, vocab)
                if score < 2.2 and kind == "finite":
                    dropped.append({"sid": sid, "reason": f"low claim score {score}", "text": clause_text[:160]})
                    continue
                sro = draft_sro(clause_text, matcher, vocab)
                inherited = False
                if kind == "participle":
                    # A participial clause inherits the previous subject. Most of them are real
                    # claims ("outperforming X by 2 BLEU"); a few are bare adjuncts ("Given Y",
                    # "controlling for Z") that assert nothing checkable. Only the latter are dropped.
                    adjunct_like = bool(ADJUNCT_START_RE.match(clause_text))
                    has_signal = (
                        sro.get("relation") not in (None, "asserts")
                        or bool(measure_numbers(clause_text))
                        or bool(re.search(r"\b(outperform\w*|surpass\w*|better than|more than|less than|"
                                          r"compared (?:to|with)|than)\b", clause_text, re.I))
                    )
                    if adjunct_like and not has_signal:
                        dropped.append({"sid": sid, "reason": "participial adjunct without a checkable relation",
                                        "text": clause_text[:160]})
                        continue
                    if previous_subject:
                        sro["subject"] = previous_subject
                        sro["subject_type"] = previous_subject_type or "unknown"
                        sro["subject_source"] = "inherited_from_previous_clause"
                        sro["subject_type_source"] = "inheritance"
                        inherited = True
                    elif "," in clause_text:
                        # "Using the dataset, we show that ..." — the main clause is in the same
                        # span, so the clause stands on its own; keep the draft subject.
                        sro["subject_source"] = "own_surface"
                    else:
                        # no antecedent and no main clause in the span: keep the claim, but leave the
                        # subject unresolved so the checks flag it instead of inventing one
                        sro["subject"] = None
                        sro["subject_type"] = "unknown"
                        sro["subject_source"] = "unresolved_participle"
                if kind == "participle" and not sro.get("subject_source"):
                    sro["subject_source"] = "own_surface"
                if kind == "finite" and sro.get("subject"):
                    previous_subject = sro["subject"]
                    previous_subject_type = sro.get("subject_type")
                abs_start = sentence["start"] + cs
                abs_end = sentence["start"] + ce
                candidate = {
                    "cid": "",
                    "sid": sid,
                    "block_id": block["block_id"],
                    "page": block["page"],
                    "section": block["section"],
                    "section_category": block["section_category"],
                    "sentence_text": sentence["text"],
                    "claim": clause_text,
                    "clause_kind": kind,
                    "claim_span": {"start": abs_start, "end": abs_end,
                                   "locator": f"{block['locator_base']}:c{abs_start}-{abs_end}"},
                    "claim_is_verbatim": clause_text in block["text"],
                    "sro": sro,
                    "qualifiers": extract_qualifiers(sentence["text"], clause_text, sro.get("scope_prefix")),
                    "modality": detect_modality(sentence["text"], clause_text),
                    "polarity": detect_polarity(clause_text),
                    "score": score,
                    "score_reasons": reasons,
                    "checks": [],
                }
                if inherited or kind == "participle":
                    candidate["evidence_scope"] = "sentence"
                candidate["checks"] = quality_checks(candidate, sentence_rec, block, vocab)
                candidates.append(candidate)

    # dedupe on normalised claim text, keeping the longest surface form
    seen: dict[str, dict] = {}
    kept: list[dict] = []
    for candidate in candidates:
        key = re.sub(r"[^a-z0-9]+", " ", candidate["claim"].lower()).strip()
        if key in seen:
            kept_entry = seen[key]
            kept_entry.setdefault("merged_from", []).append(candidate["claim_span"]["locator"])
            # keep the first candidate's text AND span: swapping in a longer surface form would
            # leave claim/span/checks describing different strings
            continue
        seen[key] = candidate
        kept.append(candidate)

    kept.sort(key=lambda c: (FOCUS_PRIORITY.get(c["section_category"], 20), c["block_id"],
                             c["claim_span"]["start"]))
    kept = kept[:max_candidates]
    for i, candidate in enumerate(kept, start=1):
        candidate["cid"] = f"C{i:03d}"
        candidate["labels"] = sorted({c["code"] for c in candidate["checks"]})

    return {
        "candidates": kept,
        "dropped": dropped[:200],
        "focus_blocks": [
            {"block_id": b["block_id"], "locator": b["locator_base"], "section": b["section"],
             "section_category": b["section_category"], "sentences": len(b.get("sentences") or []),
             "chars": len(b["text"])}
            for b in focus_blocks
        ],
        "notes": notes,
        "stats": {
            "focus_paragraphs": len(focus_blocks),
            "sentences_in_focus": sum(len(b.get("sentences") or []) for b in focus_blocks),
            "candidates": len(kept),
            "dropped": len(dropped),
            "assertions_per_paragraph": round(len(kept) / len(focus_blocks), 2) if focus_blocks else 0.0,
            "labelled_candidates": sum(1 for c in kept if c["labels"]),
        },
        "vocab_version": vocab.get("version", "1.0"),
    }
