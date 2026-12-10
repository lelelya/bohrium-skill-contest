"""noter.py — section tree, six fields, knowledge items, and the Markdown renderer.

Former modules sections/cards/knowledge/report are merged here: they share the
sentence/term logic and are always used together. The invariants: section tree follows
the paper's own headings (junk headings rejected, references/appendix separated, table
blocks and captions excluded), each of the six fields is a verbatim sentence with a
locator (or `not_reported` with the search scope), knowledge items are normalised and
conflicting definitions are kept side by side, and the renderer only prints quotes.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .reader import norm_space, match_norm, parse_locator


"""Section tree: the paper's own skeleton, with junk headings removed.

`structure.build()` proposes sections from typographic evidence.  On real
papers that evidence also fires inside tables (numbers at the start of a line
look like "1.0 Introduction") and inside figure pages, so this module applies
the checks that a reader applies without thinking:

  * a heading contains words, not only numbers/symbols;
  * a table row is not a heading (several numeric tokens, no prose);
  * consecutive identical headings are one section (repeated figure pages);
  * everything from "References"/"Bibliography" on is a reference region, not
    body prose, and appendices are separated from the body.

If nothing plausible survives, the tree degrades to per-page pseudo sections and
says so (`degraded: true`) instead of pretending the paper had no structure.
"""

import re
from typing import Any, Dict, List, Optional, Tuple


REFERENCE_TITLES = {
    "references", "reference", "bibliography", "works cited", "literature cited",
    "references and notes", "notes and references",
}
BACK_MATTER_TITLES = {
    "acknowledgments", "acknowledgements", "acknowledgment", "author contributions",
    "supplementary material", "supplementary materials", "supporting information",
    "funding", "conflict of interest", "conflicts of interest", "ethics statement",
}
APPENDIX_TITLE_RE = re.compile(
    r"^(?:appendix|appendices|supplementary|supporting information|附录)\b", re.I
)

ROLE_RULES: List[Tuple[str, re.Pattern]] = [
    ("abstract", re.compile(r"^(?:abstract|summary|摘要)\b", re.I)),
    ("limitation", re.compile(r"\b(?:limitations?|limitation of|局限|不足|研究局限)\b", re.I)),
    ("conclusion", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:conclusions?|concluding remarks|discussion and conclusion|结论|总结|讨论与结论)\b", re.I)),
    ("discussion", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:discussions?|讨论)\b", re.I)),
    ("related_work", re.compile(r"related work|prior work|literature review|相关工作|文献综述", re.I)),
    ("background", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:background|preliminaries|preliminary|相关工作|背景)\b", re.I)),
    ("data", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:data|datasets?|data and (?:setup|materials?)|materials?|数据|数据集)\b", re.I)),
    ("method", re.compile(r"method|approach|model|architecture|implementation|training|algorithm|方法|模型|架构|实现|训练", re.I)),
    ("experiment", re.compile(r"experiment|evaluation|setup|实验|评估", re.I)),
    ("results", re.compile(r"result|analysis|findings|结果|分析", re.I)),
    ("introduction", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:introduction|引言|前言)\b", re.I)),
    ("references", re.compile(r"references|bibliography|参考文献", re.I)),
    ("appendix", APPENDIX_TITLE_RE),
    ("back_matter", re.compile(r"acknowledg|supplementary|funding|author contributions|致谢|补充材料", re.I)),
]

NUMBER_PREFIX_RE = re.compile(
    r"^\s*(?:(?P<num>(?:\d+|[A-Z])(?:\.\d+)*)\.?|(?P<roman>[IVX]{1,5})\.)\s+(?P<rest>\S.*)$"
)
NUMERIC_TOKEN_RE = re.compile(r"^[\(\)\[\]\d.,;:%×·+\-−–/=<>^_|]+$")
WORD_RE = re.compile(r"[A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff'\-]*")
MATH_CHARS_RE = re.compile(r"[=+\-−×÷≤≥≠≈∑∏∫√∂∇∞∈∉⊂⊃∪∩→←↔⇒⇔±∓·⋅∘⊗⊕^_<>]")


def looks_like_table_row(text: str) -> bool:
    raw = norm_space(text)
    if not raw or len(raw) > 400:
        return False
    tokens = raw.split()
    if len(tokens) < 2:
        return False
    numeric = sum(1 for t in tokens if NUMERIC_TOKEN_RE.match(t))
    words = [t for t in tokens if WORD_RE.search(t)]
    return numeric >= max(2, int(0.5 * len(tokens))) and len(words) <= 1


def looks_like_table_block(text: str) -> bool:
    raw = norm_space(text)
    if not raw:
        return False
    tokens = raw.split()
    if len(tokens) < 10:
        return False
    numeric = sum(1 for t in tokens if NUMERIC_TOKEN_RE.match(t))
    short = sum(1 for t in tokens if len(t) <= 3 and not t.isalpha())
    numeric_ratio = numeric / float(len(tokens))
    short_ratio = short / float(len(tokens))
    if numeric_ratio >= 0.45:
        return True
    return numeric_ratio >= 0.30 and short_ratio >= 0.28


def strip_number(text: str) -> Tuple[str, str]:
    raw = norm_space(text)
    m = NUMBER_PREFIX_RE.match(raw)
    if not m:
        return "", raw
    if m.group("num"):
        number = m.group("num")
    else:
        roman = m.group("roman")
        number = roman if roman in {"I", "V", "X"} else roman
    return number, norm_space(m.group("rest"))


def is_plausible_heading(text: str, title: str = "") -> bool:
    raw = norm_space(text)
    if not raw or len(raw) > 160:
        return False
    number, stripped = strip_number(raw)
    body = norm_space(title or stripped)
    if not body:
        return False
    letters = [c for c in body if c.isalpha()]
    cjk = sum(1 for c in body if "\u4e00" <= c <= "\u9fff")
    if len(letters) < 4 and cjk < 2:
        return False
    non_text = sum(1 for c in body if (not c.isalnum()) and (not c.isspace()))
    if len(body) >= 8 and non_text / float(len(body)) > 0.45:
        return False
    tokens = body.split()
    numeric = [t for t in tokens if NUMERIC_TOKEN_RE.match(t)]
    words = [t for t in tokens if WORD_RE.search(t)]
    if len(numeric) >= 2 and len(words) <= 2:
        return False
    if number and len(tokens) > 10:
        return False
    digit_tokens = sum(1 for token in tokens if re.search(r"\d", token))
    if tokens and digit_tokens / float(len(tokens)) >= 0.3 and len(words) <= 3:
        return False
    if len(tokens) > 24:
        return False
    if body.rstrip().endswith((".", "。", ";", "；", ":")):
        return False
    if re.search(r"[.!?]\s", body):
        return False
    return True


def role_of(title: str) -> str:
    text = norm_space(title)
    for role, pattern in ROLE_RULES:
        if pattern.search(text):
            return role
    return "other"


def _page_of(block_index: Dict[str, Dict[str, Any]], locator: str) -> int:
    parsed = parse_locator(locator)
    if parsed:
        return parsed["page"]
    block = block_index.get(locator) or {}
    try:
        return int(block.get("page") or 0)
    except Exception:
        return 0


def refine(payload: Dict[str, Any]) -> Dict[str, Any]:
    blocks = {b.get("locator"): b for b in (payload.get("blocks") or []) if b.get("locator")}
    raw = payload.get("sections") or []
    accepted: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    merged: List[Dict[str, str]] = []

    def attach(pages: List[Dict[str, Any]]) -> None:
        if not pages:
            return
        if accepted:
            accepted[-1]["paragraphs"].extend(pages)
            accepted[-1]["orphan_paragraphs"] = accepted[-1].get("orphan_paragraphs", 0) + len(pages)
        else:
            front_bucket.extend(pages)

    front_bucket: List[Dict[str, Any]] = []
    dropped_rows: List[Dict[str, str]] = []
    for sec in raw:
        heading = norm_space(sec.get("heading") or sec.get("title") or "")
        number, title = strip_number(heading)
        if not title:
            number, title = strip_number(sec.get("title") or "")
        paragraphs = []
        for p in sec.get("paragraphs") or []:
            text = p.get("text") or ""
            if not text.strip():
                continue
            locator = p.get("locator") or ""
            if looks_like_table_block(text) or looks_like_table_row(text):
                dropped_rows.append({"locator": locator, "text": norm_space(text)[:120]})
                continue
            paragraphs.append({"text": text, "locator": locator, "page": _page_of(blocks, locator)})
        if not is_plausible_heading(heading, title):
            dropped.append({"heading": heading, "locator": sec.get("locator"), "paragraphs": len(paragraphs)})
            if len(heading) >= 40 and len(heading.split()) >= 5 and not looks_like_table_row(heading):
                if True:
                    paragraphs = [
                        {
                            "text": heading,
                            "locator": sec.get("locator") or "",
                            "page": _page_of(blocks, sec.get("locator") or ""),
                            "rescued_from_dropped_heading": True,
                        }
                    ] + paragraphs
            attach(paragraphs)
            continue
        key = match_norm(title)
        if accepted and accepted[-1]["key"] == key:
            accepted[-1]["paragraphs"].extend(paragraphs)
            merged.append({"heading": heading, "into": accepted[-1]["heading"], "locator": sec.get("locator") or ""})
            continue
        accepted.append(
            {
                "heading": heading,
                "title": title,
                "number": number,
                "key": key,
                "level": int(sec.get("level") or 1),
                "parent": norm_space(sec.get("parent") or ""),
                "locator": sec.get("locator") or "",
                "page": _page_of(blocks, sec.get("locator") or ""),
                "paragraphs": paragraphs,
                "orphan_paragraphs": 0,
            }
        )

    degraded = False
    warnings: List[str] = []
    if not accepted:
        degraded = True
        warnings.append("no plausible section heading survived; degraded to per-page pseudo sections")
        accepted = _pseudo_sections(blocks, front_bucket)

    region = "body"
    for sec in accepted:
        title_key = match_norm(sec["title"])
        is_reference_title = title_key in REFERENCE_TITLES
        is_back_matter = title_key in BACK_MATTER_TITLES or bool(APPENDIX_TITLE_RE.search(sec["title"]))
        if is_reference_title:
            region = "references"
        elif region == "body":
            if is_reference_title:
                region = "references"
            elif is_back_matter:
                region = "appendix"
        elif region == "references":
            if not is_reference_title:
                region = "appendix"
        sec["region"] = region
        sec["role"] = role_of(sec["title"])

    _inherit_roles(accepted)

    for index, sec in enumerate(accepted, start=1):
        sec["id"] = index

    for sec in accepted:
        sec["paragraphs"] = _merge_continuations(sec["paragraphs"])

    rescued = _rescue_empty_sections(accepted, blocks, dropped_rows)

    main = [s for s in accepted if s["region"] == "body"]
    reference = [s for s in accepted if s["region"] == "references"]
    appendix = [s for s in accepted if s["region"] == "appendix"]
    if not main:
        degraded = True
        warnings.append("no body section survived; the document may be front matter only")

    return {
        "sections": accepted,
        "main": main,
        "reference_sections": reference,
        "appendix_sections": appendix,
        "front_paragraphs": front_bucket,
        "dropped_headings": dropped[:40],
        "merged_headings": merged[:40],
        "dropped_table_rows": dropped_rows[:40],
        "rescued_sections": rescued,
        "degraded": degraded,
        "warnings": warnings,
        "counts": {
            "all": len(accepted),
            "main": len(main),
            "references": sum(len(s["paragraphs"]) for s in reference),
            "appendix": len(appendix),
            "dropped_headings": len(dropped),
            "merged_headings": len(merged),
            "dropped_table_rows": len(dropped_rows),
            "rescued_sections": len(rescued),
        },
    }


def _merge_continuations(paragraphs: List[Dict[str, Any]], max_merge: int = 3) -> List[Dict[str, Any]]:
    sentence_end = (".", "!", "?", "。", "！", "？", ":", "：", ";", "；")
    merged: List[Dict[str, Any]] = []
    for paragraph in paragraphs:
        if merged:
            previous = merged[-1]
            previous_loc = parse_locator(previous.get("locator") or "") or {}
            current_loc = parse_locator(paragraph.get("locator") or "") or {}
            same_page = previous_loc.get("page") == current_loc.get("page")
            consecutive = current_loc.get("block") == (previous_loc.get("block") or 0) + 1
            count = int(previous.get("merged_count") or 1)
            text = norm_space(previous.get("text") or "")
            nxt = (paragraph.get("text") or "").lstrip()
            continuation = bool(nxt) and (
                nxt[:1].islower() or nxt[:1].isdigit() or text.endswith(("-", ",", "\u2014", "\u2013", "\uff0c"))
            )
            if same_page and consecutive and count < max_merge and not text.endswith(sentence_end) and continuation:
                previous["text"] = norm_space(text + " " + nxt)
                previous["merged_locators"] = list(previous.get("merged_locators") or []) + [paragraph.get("locator")]
                previous["merged_count"] = count + 1
                continue
        merged.append(dict(paragraph))
    return merged


def _rescue_empty_sections(
    accepted: List[Dict[str, Any]],
    blocks: Dict[str, Dict[str, Any]],
    dropped_rows: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    rescued: List[Dict[str, Any]] = []
    dropped_locators = {row["locator"] for row in dropped_rows}
    for sec in accepted:
        if sec["paragraphs"] or sec["region"] != "body":
            continue
        parsed = parse_locator(sec["locator"]) or {}
        page = parsed.get("page")
        if not page:
            continue
        for offset in (1, 2):
            candidate_locator = "p%d:b%d" % (page, int(parsed.get("block") or 0) + offset)
            block = blocks.get(candidate_locator)
            if not block:
                continue
            if block.get("kind") == "heading" or candidate_locator in dropped_locators:
                continue
            text = norm_space(block.get("text") or "")
            if len(text) < 120 or looks_like_table_block(text):
                continue
            if not text.rstrip().endswith((".", "!", "?", "。", "！", "？")):
                continue
            sec["paragraphs"].append({"text": text, "locator": candidate_locator, "page": page})
            sec["rescued_paragraphs"] = 1
            rescued.append({"section": sec["heading"], "locator": candidate_locator,
                            "reason": "heading had no paragraph; the next prose block on the page belongs to it"})
            break
    return rescued


ROLE_PARENTS = {
    "related_work", "background", "method", "experiment", "results",
    "data", "conclusion", "limitation", "discussion",
}
ROLE_WEAK = {"other", "method", "experiment", "results", "data", "discussion"}


def _inherit_roles(accepted: List[Dict[str, Any]]) -> None:
    by_heading = {match_norm(s["heading"]): s for s in accepted}
    by_title = {match_norm(s["title"]): s for s in accepted}
    stack: List[Dict[str, Any]] = []
    for sec in accepted:
        while stack and stack[-1]["level"] >= sec["level"]:
            stack.pop()
        parent = by_heading.get(match_norm(sec.get("parent") or "")) or by_title.get(
            match_norm(sec.get("parent") or "")
        )
        if parent is None and stack and sec["level"] > 1:
            parent = stack[-1]
        if parent is not None and parent is not sec and parent["role"] in ROLE_PARENTS and sec["role"] in ROLE_WEAK:
            sec["role"] = parent["role"]
            sec["role_inherited_from"] = parent["heading"]
        stack.append(sec)


def _pseudo_sections(blocks: Dict[str, Dict[str, Any]], front: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_page: Dict[int, List[Dict[str, Any]]] = {}
    for loc, block in blocks.items():
        if block.get("kind") not in ("paragraph", "unknown", None, ""):
            continue
        page = int(block.get("page") or 0)
        by_page.setdefault(page, []).append(
            {"text": block.get("text") or "", "locator": loc, "page": page}
        )
    out: List[Dict[str, Any]] = []
    for page in sorted(by_page):
        paragraphs = sorted(by_page[page], key=lambda p: (parse_locator(p["locator"]) or {}).get("block", 0))
        out.append(
            {
                "heading": "Page %d" % page,
                "title": "Page %d" % page,
                "number": "",
                "key": "page %d" % page,
                "level": 1,
                "parent": "",
                "locator": paragraphs[0]["locator"] if paragraphs else "",
                "page": page,
                "paragraphs": paragraphs,
                "orphan_paragraphs": 0,
            }
        )
    if front and out:
        out[0]["paragraphs"] = front + out[0]["paragraphs"]
    return out


def section_text(sec: Dict[str, Any], limit: int = 0) -> str:
    text = " ".join(norm_space(p.get("text") or "") for p in sec.get("paragraphs") or [])
    text = norm_space(text)
    if limit and len(text) > limit:
        return text[:limit].rsplit(" ", 1)[0] + " ..."
    return text

"""Six report fields and per-section notes, every one of them anchored.

The paper supplies the sentences; this module only *selects* them.  A field's
`text` is the verbatim sentence(s) that answer it, and `evidence` carries the
same sentence with the locator where it was found, so a reviewer can jump to
the page and read it.  Nothing is paraphrased by the script, and a field with no
matching sentence is reported as `not_reported` together with what was searched
-- that is a finding, not a gap to be filled with a guess.

Fields: research_question, data, method (with `conditions`), findings (with
`results`), conclusions, limitations.

Section notes follow the paper's own skeleton: purpose / methods / results /
conclusion per section, plus key points, all extractive.
"""

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple


ABBREVIATIONS = {
    "e.g.", "i.e.", "et al.", "al.", "fig.", "figs.", "eq.", "eqs.", "sec.", "secs.",
    "tab.", "tabs.", "no.", "nos.", "vs.", "cf.", "approx.", "ref.", "refs.",
    "dr.", "prof.", "st.", "inc.", "ltd.", "u.s.", "u.k.", "resp.", "etc.",
    "mr.", "ms.", "mrs.", "ph.d.", "vol.", "pp.", "ch.", "app.", "supp.",
}
BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+")
CJK_BOUNDARY_RE = re.compile(r"(?<=[\u3002\uff01\uff1f])\s*")
MIN_SENT_CHARS = 24
MIN_SENT_LETTERS = 12


def _is_boundary(text: str, pos: int) -> bool:
    left = text[:pos].rstrip()
    words = left.split()
    last = words[-1].lower() if words else ""
    if last in ABBREVIATIONS:
        return False
    if re.fullmatch(r"(?:[a-z]\.)+[a-z]?", last):
        return False
    if re.fullmatch(r"\d+\.", last):
        return True
    return True


def split_sentences(text: str) -> List[str]:
    raw = norm_space(text)
    if not raw:
        return []
    raw = re.sub(r"(?<=[a-z\)])\.(\d{1,2})(?=\s+[A-Z])", ". ", raw)
    sentences: List[str] = []
    start = 0
    for m in BOUNDARY_RE.finditer(raw):
        if not _is_boundary(raw, m.start()):
            continue
        chunk = raw[start:m.start()].strip()
        if chunk:
            sentences.append(chunk)
        start = m.end()
    tail = raw[start:].strip()
    if tail:
        sentences.append(tail)
    if any("\u3000" <= ch <= "\u9fff" for ch in raw):
        pieces: List[str] = []
        for sent in sentences:
            cuts = CJK_BOUNDARY_RE.split(sent)
            pieces.extend(c.strip() for c in cuts if c.strip())
        sentences = pieces
    return [s for s in sentences if _usable(s)]


def _usable(sentence: str) -> bool:
    if len(sentence) < MIN_SENT_CHARS or len(sentence) > 1600:
        return False
    letters = sum(1 for c in sentence if c.isalpha())
    if letters < MIN_SENT_LETTERS:
        return False
    if letters / float(max(1, len(sentence))) < 0.35:
        return False
    return True


FieldCues = List[Tuple[str, float]]

CUES: Dict[str, FieldCues] = {
    "research_question": [
        (r"\bwe (?:propos|present|introduc|stud|investigat|address|examin|explor|aim|show|demonstrat|describ|ask)\w*\b", 3.0),
        (r"\bthis (?:paper|work|study|article|report)\b", 2.4),
        (r"\b(?:research question|our goal|the goal of|the question|we ask|whether|hypothes)\w*\b", 2.2),
        (r"\b(?:motivat|challeng|problem|purpose)\w*\b", 1.0),
        (r"\bfirst (?:study|work|to)\b", 1.4),
        (r"\?$", 1.2),
        (r"本文|本研究|我们(?:提出|研究|关注|探讨|考察|构建)|研究问题|目的是|旨在", 3.0),
        (r"是否|如何|为什么", 1.0),
    ],
    "data": [
        (r"\b(?:dataset|data set|corpus|benchmark|corpora)\b", 2.4),
        (r"\bwe (?:use|used|collect|gather|train on|trained on|evaluate on|annotate|fine-tune on)\b", 1.6),
        (r"\b(?:consists? of|contains?|comprises?|composed of|split into|training set|test set|validation set|sentence pairs?)\b", 1.8),
        (r"\b(?:sentences?|examples?|samples?|images?|documents?|tokens?|requests?|patients?|participants?|instances?|questions?)\b", 1.1),
        (r"\b\d[\d,\.]*\b", 0.9),
        (r"数据集|语料库|样本|数据|采集|收集|划分|训练集|测试集|验证集", 2.2),
        (r"共?包含|共计", 1.0),
    ],
    "method": [
        (r"\bwe (?:train|use|apply|compute|optimize|fine-tune|finetune|pre-?train|adopt|implement|run|evaluate|measure)\b", 2.6),
        (r"\b(?:model|architecture|algorithm|network|encoder|decoder|attention|loss|objective|optimizer|classifier|regression)\b", 1.1),
        (r"\b(?:learning rate|batch size|dropout|epochs?|steps?|layers?|heads?|hidden size|warmup|trees?|depth|hyper-?parameters?)\b", 1.6),
        (r"\b\d[\d,\.]*\b", 0.7),
        (r"我们(?:使用|采用|训练|构建|设置|实现|提出)|方法|模型|算法|架构|实验", 1.5),
        (r"学习率|批量|批次|轮数|深度|棵树|参数", 1.5),
    ],
    "findings": [
        (r"\b(?:achiev|improv|outperform|reach|increase|decreas|reduc|gain|surpass|state[- ]of[- ]the[- ]art|better|higher|lower|worse|boost|drop)\w*\b", 2.0),
        (r"\b(?:bleu|f1|accuracy|precision|recall|auc|rmse|mae|perplexity|throughput|latency|error rate|loss|score|map|mrr)\b", 2.2),
        (r"\b(?:table|figure|fig\.|tab\.)\s*\d", 1.0),
        (r"\d+(?:\.\d+)?\s*%|\bby\s+\d|\bfrom\s+\d", 1.6),
        (r"\b\d[\d,\.]*\b", 0.8),
        (r"结果|表明|显示|提高|降低|提升|下降|达到|优于|准确率|召回率|吞吐量|时延", 1.8),
    ],
    "conclusions": [
        (r"\b(?:in conclusion|to conclude|we conclude|conclusions?|in summary|overall|we believe|we hope|these results suggest|we expect)\b", 2.6),
        (r"\b(?:future work|future research|next steps?)\b", 1.0),
        (r"\b(?:demonstrat|indicat|suggest|show)\w* that\b", 0.9),
        (r"结论|总之|综上|因此|表明|未来工作|后续工作", 2.0),
    ],
    "limitations": [
        (r"\blimitations?\b", 3.6),
        (r"\bfuture (?:work|research|studies)\b", 2.6),
        (r"\b(?:cannot|can not|did not|do not|could not|not evaluated|not reported|not tested|not considered)\b", 2.0),
        (r"\bwe leave\b|\bbeyond the scope\b|\bout of scope\b", 2.4),
        (r"\b(?:only|however|although|but|remains?|restrict|restricted|drawback|weakness|limited|assume|assumption|bias|caveat)\b", 0.9),
        (r"\b(?:small|single|narrow|specific|limited)\b", 0.6),
        (r"局限|不足|仅适用|只适用|未评估|未考虑|无法|未来工作|后续工作|有待|限制", 2.0),
    ],
}

COMPILED_CUES: Dict[str, List[Tuple[re.Pattern, float]]] = {
    field: [(re.compile(pattern, re.I), weight) for pattern, weight in cues] for field, cues in CUES.items()
}

SECTION_PRIORS: Dict[str, Dict[str, float]] = {
    "research_question": {"abstract": 1.0, "introduction": 1.0, "method": 0.35, "experiment": 0.3,
                          "results": 0.3, "conclusion": 0.4, "related_work": 0.3, "background": 0.3,
                          "data": 0.3, "discussion": 0.5, "limitation": 0.2, "other": 0.45},
    "data": {"data": 1.25, "method": 0.9, "experiment": 1.0, "abstract": 0.8, "introduction": 0.55,
             "results": 0.5, "conclusion": 0.2, "related_work": 0.2, "background": 0.2,
             "discussion": 0.3, "limitation": 0.2, "other": 0.35},
    "method": {"method": 1.25, "experiment": 1.0, "data": 0.6, "abstract": 0.7, "introduction": 0.5,
               "results": 0.4, "conclusion": 0.2, "related_work": 0.25, "background": 0.3,
               "discussion": 0.3, "limitation": 0.2, "other": 0.4},
    "findings": {"results": 1.35, "experiment": 1.1, "abstract": 0.9, "introduction": 0.55,
                 "conclusion": 0.7, "method": 0.3, "discussion": 0.6, "related_work": 0.15,
                 "background": 0.15, "data": 0.4, "limitation": 0.3, "other": 0.3},
    "conclusions": {"conclusion": 1.45, "discussion": 1.15, "abstract": 0.7, "results": 0.5,
                    "introduction": 0.35, "method": 0.15, "experiment": 0.2, "related_work": 0.1,
                    "background": 0.1, "data": 0.1, "limitation": 0.5, "other": 0.25},
    "limitations": {"limitation": 1.7, "discussion": 1.0, "conclusion": 0.8, "results": 0.25,
                    "abstract": 0.2, "introduction": 0.2, "method": 0.2, "experiment": 0.2,
                    "related_work": 0.1, "background": 0.1, "data": 0.1, "other": 0.15},
}

THRESHOLDS = {
    "research_question": 2.6,
    "data": 3.0,
    "method": 3.0,
    "findings": 3.8,
    "conclusions": 3.0,
    "limitations": 3.6,
}


def _sentence_score(sentence: str, field: str, role: str) -> float:
    score = 0.0
    for pattern, weight in COMPILED_CUES[field]:
        if pattern.search(sentence):
            score += weight
    if score <= 0:
        return 0.0
    if field == "data":
        if SIZE_RE.search(sentence):
            score += 1.2
        if re.search(r"(?i)\bwe (?:use|used|train|trained|fine-tune|fine-tuned)\b", sentence):
            score += 1.0
        if re.search(r"(?i)\bbenchmark\b", sentence):
            score += 1.0
        hits = sum(1 for name in KNOWN_BENCHMARKS
                   if re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", sentence.lower()))
        if hits >= 2:
            score += 1.0
    if field == "findings":
        metric = METRIC_RE.search(sentence)
        if metric and _nearest_number(sentence, metric):
            score += 1.5
    score *= SECTION_PRIORS[field].get(role, 0.4)
    length = len(sentence)
    if length < 60:
        score *= 0.8
    elif length > 500:
        score *= 0.85
    digits = sum(1 for c in sentence if c.isdigit())
    if digits / float(max(1, length)) > 0.30:
        score *= 0.5
    if sentence.count("(") > 4 or sentence.count("=") > 2:
        score *= 0.8
    if re.match(r"^[a-z(\[]", sentence):
        score *= 0.85
    return round(score, 3)


class Candidate:
    __slots__ = ("sentence", "locator", "page", "section_id", "section_heading", "role")

    def __init__(self, sentence: str, locator: str, page: int, section_id: int, heading: str, role: str):
        self.sentence = sentence
        self.locator = locator
        self.page = page
        self.section_id = section_id
        self.section_heading = heading
        self.role = role

    def as_evidence(self) -> Dict[str, Any]:
        return {"locator": self.locator, "page": self.page, "quote": self.sentence}

    def sort_key(self, score: float) -> Tuple[float, int, int, str]:
        parsed = parse_locator(self.locator) or {}
        return (-score, int(parsed.get("page") or 0), int(parsed.get("block") or 0), self.sentence)


def build_candidates(main_sections: List[Dict[str, Any]], limit_chars: int = 400) -> List[Candidate]:
    pool: List[Candidate] = []
    seen: set = set()
    for sec in main_sections:
        for paragraph in sec.get("paragraphs") or []:
            text = norm_space(paragraph.get("text") or "")
            if not text or len(text) < MIN_SENT_CHARS:
                continue
            if looks_like_table_block(text):
                continue
            locator = paragraph.get("locator") or ""
            page = int(paragraph.get("page") or 0)
            for sentence in split_sentences(text):
                if not re.search(r"[.!?\u3002\uff01\uff1f]\s*[\"')\]]?$", sentence.strip()):
                    continue  # never quote a fragment cut by the layout
                stripped = sentence.strip()
                if stripped[:1].islower() or stripped[:1] in ",;:":
                    continue  # never start a quote mid-sentence either
                if _looks_tabular(sentence):
                    continue
                if len(sentence) > limit_chars:
                    sentence = sentence[:limit_chars].rsplit(" ", 1)[0].rstrip(",;:")
                key = match_norm(sentence)
                if key in seen:
                    continue
                seen.add(key)
                pool.append(Candidate(sentence, locator, page, int(sec.get("id") or 0), sec.get("heading") or "", sec.get("role") or "other"))
    return pool


NUMERIC_TOKEN_RE = re.compile(r"^[\(\)\[\]\d.,;:%×·+\-−–/=<>^_|]+$")
BASE_RE = re.compile(r"^\[?\d+\]?$")
PROSE_START_RE = re.compile(
    r"^(?:we|our|this|these|those|the|a|an|in|for|to|it|they|here|while|since|because|however|"
    r"although|moreover|furthermore|such|there|its|their|as|at|by|on|with|when|if|one)\b",
    re.I,
)
FUNCTION_WORD_RE = re.compile(
    r"(?i)\b(?:we|our|is|are|was|were|the|a|an|of|to|for|by|from|with|and|or|that|this|these|"
    r"which|can|be|has|have|not|only|also|used|use|using)\b"
)
VERB_CUE_RE = re.compile(
    r"(?i)\b(?:train|trained|tested|evaluated|used|achieved|improved|shows?|reports?|describe[sd]?|"
    r"propose[sd]?|present[sd]?|measure[sd]?|obtain[sd]?)\b"
)


def _looks_tabular(sentence: str) -> bool:
    tokens = sentence.split()
    count = len(tokens)
    if count < 6:
        return False
    numeric = sum(1 for token in tokens if NUMERIC_TOKEN_RE.match(token))
    short = sum(1 for token in tokens if len(token) <= 3 and not token.isalpha())
    caps = sum(1 for token in tokens if len(token) >= 2 and token.isupper() and any(c.isalpha() for c in token))
    function = sum(1 for token in tokens if FUNCTION_WORD_RE.fullmatch(token.strip('.,;:()[]"\'')))
    bare = sum(1 for token in tokens if BASE_RE.fullmatch(token))
    numeric_ratio = numeric / float(count)
    short_ratio = short / float(count)
    caps_ratio = caps / float(count)
    function_ratio = function / float(count)
    bare_ratio = bare / float(count)
    prose = bool(PROSE_START_RE.match(sentence)) and function_ratio >= 0.12 and VERB_CUE_RE.search(sentence)
    if prose and not (caps_ratio >= 0.30):
        return False
    if numeric_ratio >= 0.30:
        return True
    if numeric_ratio >= 0.18 and short_ratio >= 0.28:
        return True
    if bare_ratio >= 0.20:
        return True
    if caps_ratio >= 0.30 and function_ratio < 0.15:
        return True
    return False


PARAM_VALUE = (
    r"([0-9]+(?:[.,][0-9]+)?"
    r"(?:\s*[eE][-+]?[0-9]+)?"
    r"(?:\s*[×x]\s*10\s*[\^\-\u2212]?\s*\d+)?"
    r"(?:\s*(?:%|k|m|b|gb|tb|ms|s|h|hours?|days?|minutes?))?)"
)
PARAM_RE = re.compile(
    r"(?i)\b("
    r"batch size|batch|learning rate|dropout|weight decay|layers?|heads?|hidden size|hidden units?|"
    r"warm-?up steps?|warmup|training steps?|steps?|epochs?|trees?|maximum depth|max(?:imum)? depth|depth|"
    r"parameters?|beam size|beam|vocabulary size|embedding size|"
    r"temperature|momentum|threshold|window size|kernel size|"
    r"学习率|批量大小|批次大小|最大深度|深度|棵树|轮数|训练轮数"
    r")\b\s*(?:of|=|:|is|was|are|were|at)?\s*" + PARAM_VALUE + r"(?![0-9])",
)
NUMBER_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)*)(?:\s*(%|percent|points?|million|billion|k|m|b)(?![A-Za-z]))?", re.I)
METRIC_RE = re.compile(
    r"(?<![-\w])(bleu|f1(?: score)?|accuracy|precision|recall|auc|roc[- ]auc|rmse|mae|mse|perplexity|"
    r"throughput|latency|error rate|wer|cer|map|mrr|exact match|em|loss|"
    r"吞吐量|时延|延迟|准确率|召回率|精确率|降幅|增幅|响应时间)\b",
    re.I,
)
SIZE_RE = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(million|billion|thousand|k|m|b)?\s*"
    r"(sentence pairs?|sentences?|pairs?|examples?|samples?|images?|documents?|tokens?|requests?|"
    r"questions?|instances?|records?|videos?|hours?|gb|tb|mb|"
    r"条请求|条记录|条数据|条|个|例|篇|份|张|句|小时|天|分钟)\b",
    re.I,
)
DATA_CUE_RE = re.compile(
    r"(?i)(\b(?:dataset|data set|corpus|corpora|benchmark|training data|training set|test set|"
    r"we train|trained on|collected|annotated)\b|数据集|语料库|样本|采集|收集|训练集|测试集|验证集)"
)
_KNOWN_BENCHMARKS = {
    "glue", "squad", "squad v1.1", "squad v2.0", "swag", "wmt", "wmt 2014", "imagenet", "coco",
    "ms marco", "mnli", "sst-2", "qqp", "qnli", "rte", "cola", "sts-b", "mrpc", "wnli",
    "penn treebank", "conll", "wikitext", "cifar", "cifar-10", "cifar-100", "mnist", "librispeech",
}
KNOWN_BENCHMARKS = tuple(sorted(_KNOWN_BENCHMARKS, key=lambda name: (-len(name), name)))
DIRECTION_UP_RE = re.compile(r"(?i)\b(?:improv|increas|gain|surpass|outperform|better|higher|boost|reaches|achiev)\w*\b")
DIRECTION_DOWN_RE = re.compile(r"(?i)\b(?:decreas|reduc|lower|drop|fall|fewer|worse)\w*\b")


SUPERSCRIPT_MAP = str.maketrans("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b\u207a",
                                "0123456789-+")
EXPONENT_SUFFIX = r"(?:\s*[\u00d7x]\s*10\s*[\^\-\u2212]?\s*\d+|\s*[\^\-\u2212]\s*\d+|[\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b\u207a]+)?"
SYMBOL_PARAM_RE = re.compile(
    r"(?<![\w.])([A-Za-z\u03b1-\u03c9\u0391-\u03a9\u03f5\u03b5][A-Za-z0-9_]{0,10})\s*=\s*"
    r"(\d+(?:\.\d+)?" + EXPONENT_SUFFIX + r")"
)
SYMBOL_STOPWORDS = {"fig", "figure", "table", "tab", "eq", "equation", "sec", "section", "page", "p", "ref"}
PARAM_REV_RE = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*"
    r"(trees?|layers?|heads?|epochs?|steps?|parameters?|gpus?|tpus?|hours?|days?|minutes?|"
    r"棵(?:树)?|层|轮|步|块\s*gpu)\b",
    re.I,
)
HYPER_CUE_RE = re.compile(
    r"(?i)\b(learning rate|batch size|layers?|heads?|dimension|hidden|dropout|steps?|epochs?|"
    r"parameters?|trees?|depth|beam|warmup|temperature|momentum|regulariz\w*|optimizer|"
    r"attention|vocabulary|embedding)\b"
)


def _normalize_value(value: str) -> str:
    """Normalise an exponent only when the source really encodes one.

    "10⁻⁹" (superscript digits), "10−9" (unicode minus), "10^-9" and "2e-5" are
    exponent forms; "512" and "0.98" are plain numbers and must stay literal.
    """
    raw = str(value or "")
    superscripts = "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b\u207a"
    if any(ch in raw for ch in superscripts):
        match = re.fullmatch(r"(\d+(?:\.\d+)?)([%s]+)" % superscripts, raw.strip())
        if match:
            return "%s^%s" % (match.group(1), match.group(2).translate(SUPERSCRIPT_MAP))
        return raw
    text = re.sub(r"\s+", "", raw).replace("\u2212", "-").replace("\u2013", "-")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\^([-+]?\d+)", text)
    if match:
        return "%s^%s" % (match.group(1), match.group(2))
    match = re.fullmatch(r"(\d+(?:\.\d+)?)[eE]([-+]?\d+)", text)
    if match:
        return "%se%s" % (match.group(1), match.group(2))
    if re.fullmatch(r"10-\d+", text):
        return "10^%s" % text[2:]
    return raw


def _value_key(value: str) -> str:
    match = re.match(r"^\s*([0-9]+(?:[.,][0-9]+)?)", value or "")
    return match.group(1).replace(",", "") if match else (value or "").strip().lower()


def extract_symbol_conditions(candidates: Iterable[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        if not HYPER_CUE_RE.search(cand.sentence):
            continue
        for match in SYMBOL_PARAM_RE.finditer(cand.sentence):
            name = match.group(1)
            value = _normalize_value(norm_space(match.group(2)).strip().rstrip(".,;:"))
            if name.lower() in SYMBOL_STOPWORDS:
                continue
            key = (name.lower(), _value_key(value))
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "name": name,
                    "value": value,
                    "locator": cand.locator,
                    "page": cand.page,
                    "quote": cand.sentence,
                    "kind": "symbol",
                }
            )
            if len(out) >= 12:
                return out
    return out


def extract_conditions(candidates: Iterable[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        for m in PARAM_RE.finditer(cand.sentence):
            name = norm_space(m.group(1)).lower()
            value = norm_space(m.group(2)).strip().rstrip(".,;:")
            if not value or not re.search(r"\d", value):
                continue
            key = (name, _value_key(value))
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "value": value, "locator": cand.locator, "page": cand.page, "quote": cand.sentence})
            if len(out) >= 16:
                break
    for m in [(cand, match) for cand in candidates for match in PARAM_REV_RE.finditer(cand.sentence)]:
        cand, match = m
        value = norm_space(match.group(1)).strip().rstrip(".,;:")
        name = norm_space(match.group(2)).lower()
        key = (name, _value_key(value))
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "value": value, "locator": cand.locator, "page": cand.page,
                    "quote": cand.sentence, "kind": "reverse"})
        if len(out) >= 20:
            break
    for item in extract_symbol_conditions(candidates):
        key = (item["name"].lower(), _value_key(item["value"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= 24:
            break
    return out


def _in_brackets(sentence: str, position: int) -> bool:
    prefix = sentence[:position]
    return prefix.count("[") > prefix.count("]") or prefix.count("(") > prefix.count(")")


def _numbers(sentence: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for m in NUMBER_RE.finditer(sentence):
        out.append(
            {
                "text": m.group(1),
                "numeric": m.group(1).replace(",", ""),
                "unit": m.group(2) or "",
                "start": m.start(),
                "end": m.end(),
                "bracket": _in_brackets(sentence, m.start()),
            }
        )
    return out


def _nearest_number(sentence: str, match: "re.Match") -> Optional[Dict[str, Any]]:
    best: Optional[Dict[str, Any]] = None
    best_gap = 10 ** 6
    for number in _numbers(sentence):
        if number["bracket"]:
            continue
        try:
            value = float(number["numeric"])
        except ValueError:
            continue
        if 1900 <= value <= 2100 and not number["unit"]:
            continue
        if number["end"] <= match.start():
            gap = match.start() - number["end"]
        elif number["start"] >= match.end():
            gap = number["start"] - match.end()
        else:
            gap = 0
        if gap <= 80 and gap < best_gap:
            best, best_gap = number, gap
    return best


LANGUAGES = ("german", "french", "spanish", "chinese", "russian", "japanese", "korean",
             "italian", "portuguese", "dutch", "turkish", "arabic")


def _dataset_in(sentence: str) -> str:
    low = sentence.lower()
    pair = ""
    match = re.search(r"\b(" + "|".join(LANGUAGES) + r")\b", low)
    if match:
        pair = match.group(1)
    for name in KNOWN_BENCHMARKS:
        if re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", low):
            if pair and name.startswith("wmt"):
                return "%s %s" % (name, pair)
            return name
    return ""


def extract_results(candidates: Iterable[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        sentence = cand.sentence
        metric = METRIC_RE.search(sentence)
        if not metric:
            continue
        number = _nearest_number(sentence, metric)
        if not number:
            continue
        value = number["text"] + ((" " + number["unit"]) if number["unit"] else "")
        direction = ""
        if DIRECTION_UP_RE.search(sentence):
            direction = "increase"
        if DIRECTION_DOWN_RE.search(sentence):
            direction = "decrease"
        key = (metric.group(1).lower(), value.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "metric": norm_space(metric.group(1)).lower(),
                "value": value,
                "direction": direction,
                "dataset": _dataset_in(sentence),
                "locator": cand.locator,
                "page": cand.page,
                "quote": sentence,
            }
        )
        if len(out) >= 20:
            break
    return out


FIELD_ORDER = ["research_question", "findings", "data", "method", "conclusions", "limitations"]


def _select(candidates: List[Candidate], field: str, used: set, k: int = 1, threshold: Optional[float] = None) -> List[Tuple[float, Candidate]]:
    threshold = THRESHOLDS[field] if threshold is None else threshold
    scored: List[Tuple[float, Candidate]] = []
    for cand in candidates:
        if match_norm(cand.sentence) in used:
            continue
        score = _sentence_score(cand.sentence, field, cand.role)
        if score >= threshold:
            scored.append((score, cand))
    scored.sort(key=lambda pair: pair[1].sort_key(pair[0]))
    chosen: List[Tuple[float, Candidate]] = []
    seen: set = set()
    for score, cand in scored:
        key = match_norm(cand.sentence)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((score, cand))
        if len(chosen) >= k:
            break
    return chosen


def _field(status: str, text: str, evidence: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"status": status, "text": text, "evidence": evidence}
    payload.update(extra)
    return payload


def _searched(main_sections: List[Dict[str, Any]], field: str, reason: str) -> Dict[str, Any]:
    terms: List[str] = []
    for pattern, _weight in CUES[field][:4]:
        plain = re.sub(r"\\b|\(\?:|\)|\?|\\|\[\^|\]|\+|\*|\.", " ", pattern)
        terms.append(norm_space(plain)[:60])
    return {
        "field": field,
        "scope": [s.get("heading") or "" for s in main_sections],
        "cue_terms": [t for t in terms if t],
        "reason": reason,
    }


FALLBACK_ROLES: Dict[str, Tuple[str, ...]] = {
    "research_question": ("abstract", "introduction"),
    "data": ("data",),
    "method": ("method",),
    "findings": ("results", "experiment"),
    "conclusions": ("conclusion", "discussion"),
    "limitations": ("limitation",),
}


def _structural_fallback(
    field: str,
    candidates: List[Candidate],
    main_sections: List[Dict[str, Any]],
    used: set,
) -> Optional[Tuple[Candidate, str]]:
    roles = FALLBACK_ROLES.get(field)
    if not roles:
        return None
    section_ids = {int(section.get("id") or 0) for section in main_sections if section.get("role") in roles}
    pool = [cand for cand in candidates
            if cand.section_id in section_ids and match_norm(cand.sentence) not in used]
    if not pool:
        return None
    if field == "findings":
        def richness(cand: Candidate) -> Tuple[int, int]:
            return (len(re.findall(r"\d", cand.sentence)), -cand.page)

        cand = max(pool, key=richness)
        return cand, "section_number_richest_sentence"
    return pool[0], "section_opening_sentence"


def build_card(
    meta: Dict[str, Any],
    main_sections: List[Dict[str, Any]],
    candidates: List[Candidate],
) -> Dict[str, Any]:
    used: set = set()
    chosen: Dict[str, List[Tuple[float, Candidate]]] = {}
    basis: Dict[str, str] = {}
    for field in FIELD_ORDER:
        chosen[field] = _select(candidates, field, used, k=1)
        if not chosen[field]:
            fallback = _structural_fallback(field, candidates, main_sections, used)
            if fallback is not None:
                cand, why = fallback
                chosen[field] = [(0.0, cand)]
                basis[field] = why
        for _score, cand in chosen[field]:
            used.add(match_norm(cand.sentence))

    card: Dict[str, Any] = {
        "title": meta.get("title") or "",
        "authors": meta.get("authors") or [],
        "venue": meta.get("venue") or "",
        "year": meta.get("year") or "",
        "year_source": meta.get("year_source") or "",
        "identifiers": meta.get("identifiers") or {},
        "language": meta.get("language") or "",
        "n_pages": meta.get("n_pages") or 0,
        "abstract": (meta.get("abstract") or "")[:4000],
        "abstract_locator": meta.get("abstract_locator") or "",
    }

    field = "research_question"
    picks = chosen[field]
    if picks:
        cand = picks[0][1]
        if field in basis:
            card[field] = _field(
                "inferred", cand.sentence, [cand.as_evidence()], score=0.0, basis=basis[field],
                note="the paper does not state its question with the usual cues; this is the opening "
                     "sentence of the %s section" % cand.role,
            )
        else:
            card[field] = _field("reported", cand.sentence, [cand.as_evidence()], score=picks[0][0])
    else:
        card[field] = _field("not_reported", "", [], searched=_searched(main_sections, field, "no sentence matched the question cues"))

    field = "data"
    picks = chosen[field]
    datasets = extract_datasets(candidates)
    if picks:
        cand = picks[0][1]
        card[field] = _field("reported", cand.sentence, [cand.as_evidence()], score=picks[0][0], datasets=datasets, **({"basis": basis[field]} if field in basis else {}))
    elif datasets:
        first = datasets[0]
        card[field] = _field(
            "reported",
            "",
            [{"locator": first["locator"], "page": first["page"], "quote": first["quote"]}],
            score=0.0,
            datasets=datasets,
            note="no single data sentence was selected; the named datasets below are quotes from the paper",
        )
    else:
        card[field] = _field("not_reported", "", [], searched=_searched(main_sections, field, "no sentence matched the data cues"))

    field = "method"
    picks = chosen[field]
    conditions = extract_conditions(candidates)
    if picks:
        cand = picks[0][1]
        card[field] = _field("reported", cand.sentence, [cand.as_evidence()], score=picks[0][0], conditions=conditions, **({"basis": basis[field]} if field in basis else {}))
    elif conditions:
        first = conditions[0]
        card[field] = _field(
            "reported",
            "",
            [{"locator": c["locator"], "page": c["page"], "quote": c["quote"]} for c in conditions[:3]],
            score=0.0,
            conditions=conditions,
            note="method prose not selected; the recorded conditions are quotes from the paper",
        )
    else:
        card[field] = _field("not_reported", "", [], searched=_searched(main_sections, field, "no sentence matched the method cues"))

    field = "findings"
    picks = chosen[field]
    results = extract_results(candidates)
    if picks:
        cand = picks[0][1]
        card[field] = _field("reported", cand.sentence, [cand.as_evidence()], score=picks[0][0], results=results, **({"basis": basis[field]} if field in basis else {}))
    elif results:
        card[field] = _field(
            "reported",
            "",
            [{"locator": r["locator"], "page": r["page"], "quote": r["quote"]} for r in results[:3]],
            score=0.0,
            results=results,
            note="no single sentence was selected; numeric results are quoted individually",
        )
    else:
        card[field] = _field("not_reported", "", [], searched=_searched(main_sections, field, "no numeric/claim sentence matched the result cues"))

    field = "conclusions"
    picks = chosen[field]
    conclusion_sections = [s for s in main_sections if s.get("role") in ("conclusion", "discussion")]
    if picks:
        cand = picks[0][1]
        status = "reported"
        note = ""
        if not conclusion_sections and cand.role not in ("conclusion", "discussion"):
            status = "inferred"
            note = "the paper has no conclusion section; this sentence is quoted from the %s section" % cand.role
        card[field] = _field(status, cand.sentence, [cand.as_evidence()], score=picks[0][0], note=note)
    elif conclusion_sections:
        section_ids = {int(s.get("id") or 0) for s in conclusion_sections}
        pool = [cand for cand in candidates if cand.section_id in section_ids]
        if pool:
            cand = pool[0]
            section = next(s for s in conclusion_sections if int(s.get("id") or 0) == cand.section_id)
            card[field] = _field(
                "reported",
                cand.sentence,
                [cand.as_evidence()],
                score=0.0,
                basis="section_opening_sentence",
                note="quoted from the opening sentence of section '%s'" % (section.get("heading") or ""),
            )
        else:
            ordered = sorted(
                candidates,
                key=lambda c: ((parse_locator(c.locator) or {"page": 0, "block": 0}).get("page") or 0,
                               (parse_locator(c.locator) or {"page": 0, "block": 0}).get("block") or 0),
            )
            if ordered:
                cand = ordered[-1]
                card[field] = _field(
                    "inferred",
                    cand.sentence,
                    [cand.as_evidence()],
                    score=0.0,
                    basis="last_body_paragraph",
                    note="the conclusion heading has no extractable paragraph, so this is the last body "
                         "sentence before the reference list",
                )
            else:
                card[field] = _field("not_reported", "", [], searched=_searched(main_sections, field, "no body paragraph could be read"))
    else:
        card[field] = _field("not_reported", "", [], searched=_searched(main_sections, field, "no conclusion section and no conclusion cue sentence"))

    field = "limitations"
    picks = chosen[field]
    if picks:
        cand = picks[0][1]
        card[field] = _field("reported", cand.sentence, [cand.as_evidence()], score=picks[0][0],
                             **({"basis": basis[field]} if field in basis else {}))
    else:
        limitation_sections = [s for s in main_sections if s.get("role") == "limitation"]
        card[field] = _field(
            "not_reported",
            "",
            [],
            searched=_searched(
                main_sections,
                field,
                "no explicit limitation/future-work sentence was found"
                + ("; a Limitations section exists but its paragraphs produced no match" if limitation_sections else ""),
            ),
        )
    return card


def _norm_size(text: str) -> str:
    text = re.sub(r"(?<=[0-9])\s+(million|billion|thousand|k|m|b)\b", r"\1", text, flags=re.I)
    return norm_space(text)


def extract_datasets(candidates: Iterable[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        sentence = cand.sentence
        if not DATA_CUE_RE.search(sentence):
            continue
        low = sentence.lower()
        hits: List[str] = [name for name in KNOWN_BENCHMARKS
                           if re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", low)]
        for m in re.finditer(
            r"\b((?:[A-Z][\w\-]{1,}|[0-9]{4})(?:\s+(?:[A-Z][\w\-]{1,}|[0-9]{4})){0,3})\s+"
            r"(?:corpus|dataset|data set|benchmark)",
            sentence,
        ):
            hits.append(norm_space(m.group(1)))
        hits = sorted(dict.fromkeys(hits), key=lambda name: -len(name))
        size = ""
        size_match = SIZE_RE.search(sentence)
        if size_match:
            parts = [size_match.group(1)]
            if size_match.group(2):
                parts.append(size_match.group(2))
            parts.append(size_match.group(3))
            size = _norm_size(" ".join(parts))
        for name in hits:
            if re.match(r"^(?:19|20)\d{2}$", name):
                continue
            key = match_norm(name)
            if not key or key in seen:
                continue
            if any(existing.startswith(key + " ") for existing in seen):
                continue
            for shorter in [existing for existing in seen if key.startswith(existing + " ")]:
                out = [item for item in out if match_norm(item["name"]) != shorter]
                seen.discard(shorter)
            seen.add(key)
            out.append(
                {
                    "name": name,
                    "size": size,
                    "locator": cand.locator,
                    "page": cand.page,
                    "quote": sentence,
                }
            )
            if len(out) >= 12:
                return out
    return out


SECTION_CUES = {
    "purpose": [
        (r"\bwe (?:propose|present|describe|introduce|study|show|examine|investigate|argue)\b", 2.4),
        (r"\bthis (?:section|paper|work|study)\b", 2.0),
        (r"\bthe (?:goal|aim|purpose|focus) of\b|\bin this section\b|\bmotivat\w*\b", 2.0),
        (r"\b(?:why|how|whether)\b", 0.8),
        (r"本文|本研究|我们(?:提出|研究|关注|探讨|考察|构建)|目的是|旨在", 2.4),
    ],
    "methods": [
        (r"\bwe (?:train|use|apply|compute|optimize|fine-tune|pre-?train|implement|run|measure|describe)\b", 2.4),
        (r"\b(?:method|approach|architecture|algorithm|procedure|protocol|model)\b", 1.2),
        (r"\b(?:batch size|learning rate|dropout|hyper-?parameters?|optimizer|layers?|heads?)\b", 1.4),
        (r"\b\d[\d,\.]*\b", 0.6),
        (r"我们(?:使用|采用|训练|构建|设置|实现)|方法|模型|算法|架构|学习率", 1.6),
    ],
    "results": [
        (r"\b(?:achiev|improv|outperform|reach|increase|decreas|reduc|gain|surpass|better|higher|lower)\w*\b", 1.8),
        (r"\b(?:bleu|f1|accuracy|precision|recall|auc|rmse|mae|perplexity|throughput|latency|error rate|loss|score)\b", 2.0),
        (r"\b(?:table|figure|fig\.|tab\.)\s*\d", 1.0),
        (r"\d+(?:\.\d+)?\s*%|\bby\s+\d|\bfrom\s+\d", 1.4),
        (r"\b\d[\d,\.]*\b", 0.7),
        (r"结果|表明|显示|提高|降低|提升|下降|达到|优于|准确率|吞吐量|时延", 1.8),
    ],
    "conclusion": [
        (r"\b(?:in conclusion|to conclude|we conclude|in summary|overall|these results|we believe|we hope)\b", 2.4),
        (r"\b(?:therefore|thus|hence|show that|suggest that|indicat\w* that)\b", 1.2),
        (r"\b(?:future work|next steps?)\b", 0.8),
        (r"结论|总之|综上|因此|表明|未来工作|后续工作", 2.0),
    ],
    "key_point": [
        (r"\b(?:we (?:propose|show|find|demonstrate)|our (?:results?|model|method|approach)|this (?:paper|work))\b", 2.0),
        (r"\b(?:improv|outperform|achiev|reduc|increase)\w*\b", 1.0),
        (r"\b\d[\d,\.]*\b", 0.5),
        (r"本文|我们(?:提出|发现|表明)|结果表明|主要贡献", 1.8),
    ],
}

COMPILED_SECTION_CUES = {
    field: [(re.compile(pattern, re.I), weight) for pattern, weight in cues] for field, cues in SECTION_CUES.items()
}


SECTION_THRESHOLDS = {"purpose": 1.4, "methods": 2.2, "results": 1.6, "conclusion": 1.8, "key_point": 1.5}


def _best_sentence(sentences: List[Candidate], field: str, used: set) -> Tuple[Optional[Candidate], float, str]:
    scored: List[Tuple[float, Candidate]] = []
    for cand in sentences:
        if match_norm(cand.sentence) in used:
            continue
        score = 0.0
        for pattern, weight in COMPILED_SECTION_CUES[field]:
            if pattern.search(cand.sentence):
                score += weight
        if score >= SECTION_THRESHOLDS.get(field, 1.0):
            scored.append((score, cand))
    if not scored:
        return None, 0.0, ""
    scored.sort(key=lambda pair: pair[1].sort_key(pair[0]))
    return scored[0][1], scored[0][0], "cue"


def build_section_notes(main_sections: List[Dict[str, Any]], candidates: List[Candidate]) -> List[Dict[str, Any]]:
    by_section: Dict[int, List[Candidate]] = {}
    for cand in candidates:
        by_section.setdefault(cand.section_id, []).append(cand)

    notes: List[Dict[str, Any]] = []
    for sec in main_sections:
        pool = by_section.get(int(sec.get("id") or 0), [])
        heading = sec.get("heading") or ""
        note: Dict[str, Any] = {
            "id": sec.get("id"),
            "number": sec.get("number") or "",
            "heading": heading,
            "title": sec.get("title") or "",
            "level": sec.get("level") or 1,
            "role": sec.get("role") or "other",
            "locator": sec.get("locator") or "",
            "page": sec.get("page") or 0,
            "paragraphs": len(sec.get("paragraphs") or []),
        }
        if not pool:
            note.update(
                {
                    "note_status": "empty_section",
                    "purpose": "",
                    "methods": "",
                    "results": "",
                    "conclusion": "",
                    "key_points": [],
                    "evidence": [],
                    "note": "this heading has no extractable body paragraph (it may only introduce subsections)",
                }
            )
            notes.append(note)
            continue

        used: set = set()
        evidence: List[Dict[str, Any]] = []

        def take(field: str) -> Tuple[str, str]:
            cand, _score, basis = _best_sentence(pool, field, used)
            if cand is None:
                return "", ""
            used.add(match_norm(cand.sentence))
            evidence.append(cand.as_evidence())
            return cand.sentence, basis

        purpose, purpose_basis = take("purpose")
        methods, methods_basis = take("methods")
        results, results_basis = take("results")
        conclusion, conclusion_basis = take("conclusion")
        if not purpose:
            first = pool[0]
            purpose = first.sentence
            purpose_basis = "first_sentence"
            used.add(match_norm(first.sentence))
            evidence.append(first.as_evidence())
        if not conclusion:
            for cand in reversed(pool):
                if match_norm(cand.sentence) not in used:
                    conclusion = cand.sentence
                    conclusion_basis = "last_complete_sentence"
                    used.add(match_norm(cand.sentence))
                    evidence.append(cand.as_evidence())
                    break

        key_points: List[Dict[str, Any]] = []
        for _ in range(2):
            cand, _score, _basis = _best_sentence(pool, "key_point", used)
            if cand is None:
                break
            used.add(match_norm(cand.sentence))
            key_points.append({"text": cand.sentence, "locator": cand.locator, "page": cand.page})
            evidence.append(cand.as_evidence())

        summary_basis = []
        for value, basis in ((purpose, purpose_basis), (results, results_basis), (conclusion, conclusion_basis)):
            if value and basis:
                summary_basis.append(basis)
        note.update(
            {
                "note_status": "noted",
                "purpose": purpose,
                "purpose_basis": purpose_basis,
                "methods": methods,
                "methods_basis": methods_basis,
                "results": results,
                "results_basis": results_basis,
                "conclusion": conclusion,
                "conclusion_basis": conclusion_basis,
                "key_points": key_points,
                "summary_basis": summary_basis,
                "evidence": evidence,
                "locators": [e["locator"] for e in evidence],
            }
        )
        notes.append(note)
    return notes


def language_of(text: str) -> str:
    if not text:
        return "unknown"
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in text if "a" <= ch.lower() <= "z")
    cyrillic = sum(1 for ch in text if "\u0400" <= ch <= "\u04ff")
    greek = sum(1 for ch in text if "\u0370" <= ch <= "\u03ff")
    total = cjk + latin + cyrillic + greek
    if total == 0:
        return "unknown"
    if cjk / total > 0.2:
        return "zh"
    if cyrillic / total > 0.2:
        return "cyrillic-script"
    if greek / total > 0.2:
        return "greek-script"
    return "en"

"""Knowledge items: searchable, comparable units distilled from the paper.

Six kinds, all of them quoted:

    concept    an acronym or a defined term, with its long form as an alias
    method     a named procedure the paper relies on
    parameter  a named setting with a value (batch size 256, dropout 0.1, ...)
    metric     a measurement the paper reports (BLEU, F1, accuracy, ...)
    dataset    a corpus/benchmark the paper uses, with size when stated
    claim      a key statement (question, finding, conclusion, limitation)

Normalisation is deliberately conservative: lowercase, collapse whitespace,
strip wrapping punctuation, and a plural "-s" only for words longer than four
letters.  An acronym and its long form are merged into one item with an alias.
When the same term carries two *different* definitions, both are kept and share
a `conflict_group` -- the pair is more useful to a reader than a silent merge.
"""

import re
from typing import Any, Dict, Iterable, List, Optional


ACRONYM_RE = re.compile(
    r"([A-Z][A-Za-z0-9][A-Za-z0-9&\-/]{1,50}(?:\s+[A-Za-z][A-Za-z0-9&\-/]{1,30}){1,6})\s*\(([A-Z][A-Z0-9\-]{1,9})\)"
)
DEFINITION_RE = re.compile(
    r"\b(?:is defined as|is called|refers to|we define|denotes|is a measure of|is the (?:process|task|problem|ability))\b",
    re.I,
)
METHOD_NAME_RE = re.compile(
    r"\b(?:beam search|gradient descent|stochastic gradient descent|adam|sgd|dropout|"
    r"layer normalisation|layer normalization|batch normalization|attention|softmax|"
    r"backpropagation|cross[- ]entropy|beam decoding|n-gram|wordpiece|byte-pair encoding|bpe|"
    r"masked language model(?:ing)?|next sentence prediction|fine-tuning|pre-training)\b",
    re.I,
)

MAX_ITEMS = 60


def _norm_term(term: str) -> str:
    text = match_norm(term)
    text = text.strip(" .,;:()[]{}'\"")
    text = re.sub(r"\s+", " ", text)
    if len(text) > 4 and text.endswith("s") and not text.endswith("ss"):
        text = text[:-1]
    return text


def _item(kind: str, term: str, definition: str, locator: str, page: int, quote: str, **extra: Any) -> Dict[str, Any]:
    record = {
        "kind": kind,
        "term": norm_space(term),
        "canonical": _norm_term(term),
        "aliases": [],
        "definition": definition,
        "value": "",
        "locator": locator,
        "page": page,
        "quote": quote,
        "confidence": "high",
    }
    record.update(extra)
    return record


def _from_acronyms(candidates: List[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        for m in ACRONYM_RE.finditer(cand.sentence):
            long_form = norm_space(m.group(1))
            acronym = m.group(2).strip()
            if len(acronym) < 2 or len(long_form.split()) < 2:
                continue
            key = _norm_term(acronym)
            if key in seen:
                continue
            seen.add(key)
            item = _item(
                "concept",
                acronym,
                "long form: %s" % long_form,
                cand.locator,
                cand.page,
                cand.sentence,
            )
            item["aliases"] = [long_form]
            out.append(item)
            if len(out) >= 24:
                return out
    return out


def _from_definitions(candidates: List[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        if not DEFINITION_RE.search(cand.sentence):
            continue
        m = re.match(r"\s*(?:the\s+)?([A-Za-z][A-Za-z0-9\- ]{2,50})\s+(?:is defined as|is called|refers to|denotes|is a measure of)", cand.sentence, re.I)
        if not m:
            continue
        term = norm_space(m.group(1))
        key = _norm_term(term)
        if not key or key in seen or len(key) < 3:
            continue
        seen.add(key)
        out.append(_item("concept", term, cand.sentence, cand.locator, cand.page, cand.sentence, confidence="medium"))
        if len(out) >= 12:
            break
    return out


def _from_methods(candidates: List[Candidate]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for cand in candidates:
        for m in METHOD_NAME_RE.finditer(cand.sentence):
            term = norm_space(m.group(0))
            key = _norm_term(term)
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(_item("method", term, cand.sentence, cand.locator, cand.page, cand.sentence, confidence="medium"))
            if len(out) >= 14:
                return out
    return out


def _from_card(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    method = card.get("method") or {}
    for cond in method.get("conditions") or []:
        out.append(
            _item(
                "parameter",
                cond.get("name") or "",
                "",
                cond.get("locator") or "",
                int(cond.get("page") or 0),
                cond.get("quote") or "",
                value=cond.get("value") or "",
            )
        )
    findings = card.get("findings") or {}
    for result in findings.get("results") or []:
        item = _item(
            "metric",
            result.get("metric") or "",
            "",
            result.get("locator") or "",
            int(result.get("page") or 0),
            result.get("quote") or "",
            value=result.get("value") or "",
            confidence="high",
        )
        if result.get("dataset"):
            item["aliases"] = [result["dataset"]]
        out.append(item)
    data = card.get("data") or {}
    for dataset in data.get("datasets") or []:
        out.append(
            _item(
                "dataset",
                dataset.get("name") or "",
                "",
                dataset.get("locator") or "",
                int(dataset.get("page") or 0),
                dataset.get("quote") or "",
                value=dataset.get("size") or "",
            )
        )
    for field_name, label in (("research_question", "question"), ("findings", "finding"),
                              ("conclusions", "conclusion"), ("limitations", "limitation")):
        field = card.get(field_name) or {}
        text = field.get("text") or ""
        if not text:
            continue
        locator = ""
        page = 0
        evidence = field.get("evidence") or []
        if evidence:
            locator = evidence[0].get("locator") or ""
            page = int(evidence[0].get("page") or 0)
        out.append(
            _item(
                "claim",
                "%s: %s" % (label, text[:70]),
                text,
                locator,
                page,
                evidence[0].get("quote") if evidence else text,
                confidence="high" if field.get("status") == "reported" else "medium",
            )
        )
    return out


def build(card: Dict[str, Any], candidates: List[Candidate]) -> Dict[str, Any]:
    raw: List[Dict[str, Any]] = []
    raw.extend(_from_card(card))
    raw.extend(_from_acronyms(candidates))
    raw.extend(_from_definitions(candidates))
    raw.extend(_from_methods(candidates))

    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in raw:
        if not item.get("canonical") or not item.get("quote") or not item.get("locator"):
            continue
        key = (item["kind"], item["canonical"])
        groups.setdefault(key, []).append(item)

    items: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    for (kind, canonical), members in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        definitions = {match_norm(m.get("definition") or "") for m in members if m.get("definition")}
        first = members[0]
        aliases: List[str] = []
        for member in members:
            for alias in member.get("aliases") or []:
                if alias and match_norm(alias) != canonical and alias not in aliases:
                    aliases.append(alias)
            if member.get("term") and match_norm(member["term"]) != canonical and member["term"] not in aliases:
                aliases.append(member["term"])
        merged_from = [{"locator": m.get("locator"), "value": m.get("value") or ""} for m in members[1:]]
        item = dict(first)
        item["aliases"] = aliases
        item["merged_from"] = merged_from
        if len(definitions) > 1:
            group_id = "c%02d" % (len(conflicts) + 1)
            item["conflict_group"] = group_id
            conflicts.append(
                {
                    "group": group_id,
                    "kind": kind,
                    "canonical": canonical,
                    "variants": [
                        {"locator": m.get("locator"), "definition": m.get("definition") or "", "quote": m.get("quote")}
                        for m in members
                    ],
                    "note": "same term, different definitions; both kept and never merged silently",
                }
            )
        items.append(item)

    items.sort(key=lambda it: (it["kind"], it["canonical"]))
    items = items[:MAX_ITEMS]
    for index, item in enumerate(items, start=1):
        item["id"] = "k%02d" % index

    kinds: Dict[str, int] = {}
    for item in items:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
    return {"items": items, "conflicts": conflicts, "counts": kinds}


def search(items: Iterable[Dict[str, Any]], query: str, limit: int = 8) -> List[Dict[str, Any]]:
    needle = match_norm(query)
    if not needle:
        return []
    scored: List[tuple] = []
    for item in items:
        haystacks = [item.get("term") or "", item.get("definition") or "", " ".join(item.get("aliases") or []),
                     item.get("quote") or ""]
        best = 0.0
        for hay in haystacks:
            text = match_norm(hay)
            if not text:
                continue
            if needle == text:
                best = max(best, 3.0)
            elif text.startswith(needle):
                best = max(best, 2.0)
            elif needle in text:
                best = max(best, 1.0)
        if best > 0:
            scored.append((best, item.get("kind") or "", item.get("id") or "", item))
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    return [row[3] for row in scored[:limit]]

FIELD_LABELS_KEYS = ("research_question", "data", "method", "findings", "conclusions", "limitations")


FIELD_LABELS = [("research_question", "Research question"), ("data", "Data"),
                ("method", "Method and conditions"), ("findings", "Main findings"),
                ("conclusions", "Conclusions"), ("limitations", "Limitations")]
STATUS_MARK = {"reported": "reported", "inferred": "inferred", "not_reported": "NOT REPORTED"}


def _q(text, limit=0):
    text = norm_space(text)
    if limit and len(text) > limit:
        return text[:limit].rsplit(" ", 1)[0] + " ..."
    return text


def _locs(evidence):
    out = []
    for item in evidence or []:
        locator = item.get("locator")
        if locator and locator not in out:
            out.append(locator)
    return ", ".join("`%s`" % locator for locator in out)


def render_notes(notes, max_quote=500):
    card = notes.get("card") or {}
    coverage = notes.get("coverage") or {}
    lines = ["# Structured reading notes: %s" % _q(card.get("title") or "(title not recovered)", 160), ""]
    lines.append("> Extractive notes by `pa06-structured-reading-notes` v%s. Every quoted line was "
                 "re-found verbatim at the locator next to it (`p<page>:b<block>`). Fields the paper "
                 "does not report are marked `NOT REPORTED` instead of being filled in."
                 % (notes.get("version") or "?"))
    lines.append("")
    bits = []
    if card.get("authors"):
        bits.append("authors: " + "; ".join(card["authors"][:8]))
    if card.get("year"):
        bits.append("year: %s" % card["year"])
    if card.get("n_pages"):
        bits.append("pages: %s" % card["n_pages"])
    if card.get("language"):
        bits.append("language: %s" % card["language"])
    if card.get("identifiers"):
        bits.append("ids: " + ", ".join("%s=%s" % (k, v) for k, v in card["identifiers"].items()))
    if bits:
        lines += ["| | |", "|---|---|"]
        lines += ["| %s | %s |" % tuple(bit.partition(": ")[::2]) for bit in bits]
        lines.append("")
    lines += ["## Paper card", "", "| Field | Note | Status | Anchors |", "|---|---|---|---|"]
    for key, label in FIELD_LABELS:
        field = card.get(key) or {}
        lines.append("| %s | %s | %s | %s |" % (
            label, _q(field.get("text") or "", max_quote).replace("|", "/") or "-",
            STATUS_MARK.get(field.get("status") or "", field.get("status") or "?"),
            _locs(field.get("evidence") or []) or "-"))
    lines.append("")
    for key, label in FIELD_LABELS:
        field = card.get(key) or {}
        extra = []
        if key == "method":
            for cond in (field.get("conditions") or [])[:12]:
                extra.append("- condition: **%s = %s** (`%s`) - %s" % (
                    cond.get("name"), cond.get("value"), cond.get("locator"), _q(cond.get("quote") or "", 200)))
        if key == "findings":
            for result in (field.get("results") or [])[:12]:
                extra.append("- result: **%s = %s**%s%s (`%s`)" % (
                    result.get("metric"), result.get("value"),
                    (" (%s)" % result["direction"]) if result.get("direction") else "",
                    (" on %s" % result["dataset"]) if result.get("dataset") else "", result.get("locator")))
        if key == "data":
            for dataset in (field.get("datasets") or [])[:8]:
                extra.append("- dataset: **%s**%s (`%s`)" % (
                    dataset.get("name"), (" size %s" % dataset["size"]) if dataset.get("size") else "",
                    dataset.get("locator")))
        if field.get("note"):
            extra.append("- note: %s" % field["note"])
        if field.get("searched"):
            extra.append("- searched: %s" % ((field["searched"].get("reason") or "")[:300]))
        if extra:
            lines += ["", "### %s - details" % label, ""] + extra
    lines += ["", "## Sections, in the paper's own order", ""]
    for sec in notes.get("sections") or []:
        lines.append("### %s (`%s`, p%s, role=%s)" % (
            _q(sec.get("heading") or "", 140), sec.get("locator") or "?", sec.get("page") or "?", sec.get("role") or "?"))
        if sec.get("note_status") == "empty_section":
            lines += ["", "- %s" % (sec.get("note") or "no extractable body paragraph"), ""]
            continue
        lines.append("")
        for label, key in (("Purpose", "purpose"), ("Methods", "methods"), ("Results", "results"),
                           ("Conclusion", "conclusion")):
            value = sec.get(key) or ""
            if value:
                lines.append("- **%s**: %s" % (label, _q(value, max_quote)))
        for point in sec.get("key_points") or []:
            lines.append("- **Key point**: %s (`%s`)" % (_q(point.get("text") or "", max_quote), point.get("locator")))
        lines.append("")
    lines += ["## Knowledge items", "", "| id | kind | term | definition / value | anchor |", "|---|---|---|---|---|"]
    for item in notes.get("knowledge_items") or []:
        definition = item.get("definition") or (("%s %s" % (item.get("term"), item.get("value"))) if item.get("value") else "")
        lines.append("| %s | %s | %s | %s | `%s` |" % (
            item.get("id"), item.get("kind"), _q(item.get("term") or "", 40),
            _q(definition, 200).replace("|", "/"), item.get("locator") or ""))
    lines += ["", "## Coverage and honesty", ""]
    for key in ("sections_main", "sections_noted", "sections_empty", "fields_reported", "knowledge_items",
                "anchors_checked", "anchors_ok", "anchor_hit_rate", "reference_entries",
                "dropped_table_rows", "sections_degraded"):
        if key in coverage:
            lines.append("- %s: %s" % (key, coverage.get(key)))
    lines.append("- status: **%s** - %s" % (notes.get("status") or "?", notes.get("status_reason") or ""))
    gaps = [gap for gap in notes.get("degradations") or [] if gap.get("severity") == "info"]
    if gaps:
        lines += ["", "### Information gaps recorded (do not downgrade the run)", ""]
        for gap in gaps:
            lines.append("- `%s`%s %s" % (gap.get("kind") or "?", (" (%s)" % gap["field"]) if gap.get("field") else "",
                                          (gap.get("detail") or "")[:300]))
    if notes.get("uncertainties"):
        lines += ["", "### Uncertainties", ""] + ["- %s" % item for item in notes["uncertainties"]]
    return "\n".join(lines).rstrip() + "\n"


def collect_evidence(notes: Dict[str, Any]) -> List[Dict[str, Any]]:
    buckets: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def add(locator: str, quote: str, used_by: str) -> None:
        if not locator or not quote:
            return
        key = (locator, match_norm(quote))
        record = buckets.get(key)
        if record is None:
            record = {"locator": locator, "page": (parse_locator(locator) or {}).get("page") or 0,
                      "quote": quote, "used_by": []}
            buckets[key] = record
        if used_by not in record["used_by"]:
            record["used_by"].append(used_by)

    card = notes.get("card") or {}
    for key in FIELD_LABELS:
        field = card.get(key[0]) or {}
        for item in field.get("evidence") or []:
            add(item.get("locator") or "", item.get("quote") or "", "card.%s" % key[0])
        for cond in field.get("conditions") or []:
            add(cond.get("locator") or "", cond.get("quote") or "", "card.method.conditions")
        for result in field.get("results") or []:
            add(result.get("locator") or "", result.get("quote") or "", "card.findings.results")
        for dataset in field.get("datasets") or []:
            add(dataset.get("locator") or "", dataset.get("quote") or "", "card.data.datasets")
    for section in notes.get("sections") or []:
        for item in section.get("evidence") or []:
            add(item.get("locator") or "", item.get("quote") or "", "section[%s]" % (section.get("locator") or ""))
        for point in section.get("key_points") or []:
            add(point.get("locator") or "", point.get("text") or "", "section[%s].key_point" % (section.get("locator") or ""))
    for item in notes.get("knowledge_items") or []:
        add(item.get("locator") or "", item.get("quote") or "", "knowledge[%s]" % item.get("id"))
    out = sorted(buckets.values(), key=lambda record: ((parse_locator(record["locator"]) or {"page": 0})["page"],
                                                       (parse_locator(record["locator"]) or {"block": 0})["block"]))
    for index, record in enumerate(out, start=1):
        record["id"] = "e%03d" % index
    return out


def coverage_report(*, tree: Dict[str, Any], payload: Dict[str, Any], card: Dict[str, Any],
                    sections: List[Dict[str, Any]], knowledge: Dict[str, Any],
                    evidence_check: Dict[str, Any], documents: List[Dict[str, Any]],
                    degradations: List[Dict[str, Any]]) -> Dict[str, Any]:
    main = tree.get("main") or []
    noted = [section for section in sections if section.get("note_status") == "noted"]
    empty = [section for section in sections if section.get("note_status") == "empty_section"]
    statuses = {key: (card.get(key) or {}).get("status") for key in FIELD_LABELS_KEYS}
    counts = tree.get("counts") or {}
    return {
        "pages": (documents[0].get("pages") if documents else 0) or 0,
        "sections_main": len(main), "sections_noted": len(noted), "sections_empty": len(empty),
        "section_coverage": round(len(noted) / len(main), 4) if main else 0.0,
        "missing_sections": [section.get("heading") for section in empty],
        "fields": statuses,
        "fields_reported": sum(1 for value in statuses.values() if value == "reported"),
        "fields_not_reported": [key for key, value in statuses.items() if value == "not_reported"],
        "fields_inferred": [key for key, value in statuses.items() if value == "inferred"],
        "field_completeness": round(sum(1 for value in statuses.values()
                                        if value in ("reported", "inferred", "not_reported")) / 6.0, 4),
        "knowledge_items": len(knowledge.get("items") or []),
        "knowledge_conflicts": len(knowledge.get("conflicts") or []),
        "anchors_checked": evidence_check.get("checked") or 0,
        "anchors_ok": evidence_check.get("ok") or 0,
        "anchor_hit_rate": evidence_check.get("hit_rate"),
        "reference_entries": sum(len(section.get("paragraphs") or []) for section in tree.get("reference_sections") or []),
        "reference_region_excluded": bool(tree.get("reference_sections")),
        "dropped_headings": counts.get("dropped_headings") or 0,
        "dropped_table_rows": counts.get("dropped_table_rows") or 0,
        "sections_degraded": bool(tree.get("degraded")),
        "degradations": len(degradations),
    }
