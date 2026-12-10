# -*- coding: utf-8 -*-
"""Deterministic question answering over a parse pack.

The platform case may ask case-specific questions (the problem title is
"answer the question and give the evidence").  Asking the agent to hand-write a
patch for every case is both expensive and error-prone, so this module answers
what can be answered **from the parsed document alone**:

* a question that names a table (or a table column) is answered by reading that
  table's cells (max/min/entity lookup);
* otherwise the question is answered with the best-matching source sentence,
  and the sentence itself is the verbatim excerpt.

Every answer carries `answer`, `locator` and `excerpt`; `answer` is always a
verbatim fragment of the evidence block, never a paraphrase.  When no candidate
reaches the (deliberately conservative) threshold the question is left
unanswered and a degradation is recorded - nothing is invented.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import util

QUESTION_KEYS = {
    "task", "tasks", "question", "questions", "prompt", "prompts", "instruction",
    "instructions", "query", "queries", "ask", "asks", "questiontext", "request",
    "userrequest", "assignment",
}
QUESTION_STARTERS = (
    "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
    "is", "are", "was", "were", "does", "do", "did", "can", "could", "should",
    "would", "list", "describe", "explain", "compare", "identify", "give",
    "state", "report", "summarize", "extract", "find", "name", "tell",
)
STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "than", "that", "this",
    "these", "those", "of", "in", "on", "at", "to", "for", "from", "by", "with",
    "as", "is", "are", "was", "were", "be", "been", "being", "it", "its", "their",
    "there", "here", "what", "which", "who", "whom", "whose", "when", "where",
    "why", "how", "does", "do", "did", "can", "could", "should", "would", "will",
    "please", "according", "paper", "document", "study", "article", "section",
    "reported", "report", "give", "use", "using", "used", "has", "have", "had",
    "any", "some", "all", "both", "each", "more", "most", "less", "least",
    "many", "much", "you", "your", "we", "our", "they", "them", "he", "she",
    "may", "might", "must", "also", "about", "into", "over", "under", "between",
}
SUPERLATIVE_MAX = re.compile(r"\b(highest|largest|greatest|best|most|maximum|max|top)\b|最高|最大|最好|最多|最强", re.I)
SUPERLATIVE_MIN = re.compile(r"\b(lowest|smallest|least|worst|minimum|min)\b|最低|最小|最少|最弱", re.I)
TABLE_REF = re.compile(r"(?:\bTable|\bTab\.?|表)\s*([0-9]+[a-zA-Z]?)", re.I)
FIGURE_REF = re.compile(r"\bfig(?:ure)?\.?\s+([0-9]+[a-zA-Z]?)\b", re.I)
NUMBER_RE = re.compile(r"-?\d+(?:[.,]\d+)?")
WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{1,}")


def collect_questions(case: Dict[str, Any]) -> List[str]:
    raw: List[str] = []

    def walk(node: Any, key: str = "") -> None:
        if key in ("output_contract", "outputcontract", "outputs", "expected_outputs",
                   "materials", "material", "files", "resources"):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, str(k).lower())
        elif isinstance(node, list):
            for item in node:
                walk(item, key)
        elif isinstance(node, str):
            if key in QUESTION_KEYS or key.endswith("question") or key.endswith("questions"):
                raw.extend(_split_questions(node))

    walk(case or {})
    out: List[str] = []
    seen = set()
    for q in raw:
        q = _clean(q)
        if not q:
            continue
        key = re.sub(r"\s+", " ", q.lower()).strip(" ?.")
        if key in seen:
            continue
        seen.add(key)
        out.append(q)
        if len(out) >= 12:
            break
    return out


def _clean(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"[*_`#>]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(?:[-–—•\d.)]+\s*)+", "", text).strip()
    text = re.sub(r"^(?:then\s+|please\s+)?(?:q|question|answer|a)\s*(?:\d+\s*)?[:.)-]\s*",
                  "", text, flags=re.I)
    return text.strip(" \t\"'“”‘’")


def _is_question(s: str) -> bool:
    low = s.lower().strip()
    if "?" in s or "？" in s:
        return True
    first = re.match(r"([a-z]+)", low)
    if first and first.group(1) in QUESTION_STARTERS:
        return True
    if re.match(r"^(什么|哪|哪个|哪些|多少|几|是否|如何|为什么|为何|请问|请说明|请列出|请给出|"
                r"列出|比较|找出|识别|总结|概述|说明|给出)", low):
        return True
    return False


def _split_questions(text: str) -> List[str]:
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    pieces: List[str] = []
    for chunk in re.split(r"(?<=[?？])\s*", text):
        chunk = chunk.strip()
        if not chunk:
            continue
        sentences = re.split(r"(?<=[.!?])\s+", chunk)
        # the interrogative is normally the last sentence of the chunk; keeping
        # the previous one only when it is itself interrogative covers cases
        # such as "Question: ...? Why?"
        for sent in sentences[-2:]:
            sent = _clean(sent)
            if not sent or len(sent) > 400 or not _is_question(sent):
                continue
            if sent not in pieces:
                pieces.append(sent)
    return pieces


# --------------------------------------------------------------------------- #
# answering
# --------------------------------------------------------------------------- #


def answer_questions(pack: Dict[str, Any], case: Dict[str, Any]) -> Tuple[Optional[List[Dict[str, Any]]], List[Dict[str, Any]]]:
    questions = collect_questions(case)
    if not questions:
        return None, [{"kind": "no_case_questions",
                       "detail": "no question text found in case.json; answers field left empty"}]
    answers: List[Dict[str, Any]] = []
    degradations: List[Dict[str, Any]] = []
    for q in questions:
        ans = _answer_one(q, pack)
        if ans is None:
            degradations.append({"kind": "question_unanswered", "question": q,
                                 "detail": "no table cell or source sentence matched with enough evidence"})
        else:
            answers.append(ans)
    if not answers:
        return None, degradations
    return answers, degradations


def _answer_one(question: str, pack: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    table_answer = _answer_from_table(question, pack)
    if table_answer is not None:
        return table_answer
    return _answer_from_text(question, pack)


# ---- table questions ------------------------------------------------------ #


def _answer_from_table(question: str, pack: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    doc = pack.get("document") or {}
    tables = doc.get("tables") or []
    if not tables:
        return None
    qn = _norm(question)
    qwords = set(_terms(question))
    ref = TABLE_REF.search(question)
    wanted = ref.group(1).lower() if ref else ""
    candidates = []
    for t in tables:
        caption = _norm(t.get("caption") or "")
        if wanted and not any(marker in caption for marker in
                              ("table " + wanted, "tab " + wanted, "表 " + wanted, "表" + wanted)):
            continue
        rows = _clean_rows(t.get("rows") or [])
        if len(rows) < 2:
            continue
        header = rows[0]
        matches = []
        for ci, cell in enumerate(header):
            cn = _norm(cell)
            if len(cn) < 3:
                continue
            if cn in qn or (qwords and all(w in qwords for w in _terms(cell))):
                matches.append(ci)
        # prefer a numeric column over the row-label column ("Model")
        def _rank(ci: int) -> Tuple[int, int, int]:
            numeric = 0 if any(_number(r[ci]) is not None for r in rows[1:] if ci < len(r)) else 1
            label_col = 1 if ci == 0 else 0
            return (numeric, label_col, -len(header[ci]) if ci < len(header) else 0)
        for ci in sorted(matches, key=_rank):
            candidates.append((t, rows, ci))
    if not candidates:
        # a question may refer to the only table on the page
        if len(tables) == 1 and ("table" in qn or "accuracy" in qn or "score" in qn):
            rows = _clean_rows(tables[0].get("rows") or [])
            if len(rows) >= 2:
                for ci, cell in enumerate(rows[0]):
                    if _norm(cell) in qn:
                        candidates.append((tables[0], rows, ci))
                        break
    if not candidates:
        return None
    for table, rows, ci in candidates:
        answer = _table_lookup(question, table, rows, ci, pack)
        if answer is not None:
            return answer
    return None


def _table_lookup(question: str, table: Dict[str, Any], rows: List[List[str]],
                  ci: int, pack: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    header = rows[0]
    col_name = header[ci] if ci < len(header) else ""
    data = rows[1:]
    numbers = []
    for ri, row in enumerate(data):
        if ci >= len(row):
            continue
        val = _number(row[ci])
        if val is not None:
            numbers.append((val, ri))
    if not numbers:
        return None
    entity = None
    for ri, row in enumerate(data):
        label = row[0] if row else ""
        if label and _norm(label) and _norm(label) in _norm(question):
            entity = ri
            break
    if entity is not None:
        row = data[entity]
        value = row[ci] if ci < len(row) else ""
        answer = value
        method = "table:entity"
    elif SUPERLATIVE_MAX.search(question):
        best = max(numbers, key=lambda x: (x[0], -x[1]))
        row = data[best[1]]
        answer = row[0] if row and row[0] else (row[ci] if ci < len(row) else "")
        method = "table:max(%s)" % (col_name or "column %d" % ci)
    elif SUPERLATIVE_MIN.search(question):
        best = min(numbers, key=lambda x: (x[0], x[1]))
        row = data[best[1]]
        answer = row[0] if row and row[0] else (row[ci] if ci < len(row) else "")
        method = "table:min(%s)" % (col_name or "column %d" % ci)
    else:
        # no superlative and no entity: only answer a value lookup if the
        # question mentions the row label and column name explicitly
        return None
    answer = util.norm_space(answer)
    excerpt = _row_excerpt(table, row, pack)
    if not answer or not excerpt:
        return None
    if util.match_norm(answer) not in util.match_norm(excerpt) and util.match_norm(answer) not in util.match_norm(
            _block_text(pack, table.get("locator") or "")):
        return None
    return {
        "question": question,
        "answer": answer,
        "locator": table.get("locator") or "",
        "excerpt": excerpt,
        "method": method,
    }


def _row_excerpt(table: Dict[str, Any], row: List[str], pack: Dict[str, Any]) -> str:
    locator = table.get("locator") or ""
    block_text = _block_text(pack, locator)
    cells = [util.norm_space(c) for c in row if util.norm_space(c)]
    if block_text:
        for line in block_text.splitlines():
            line = line.strip()
            if not line.startswith("|"):
                continue
            if all(c in line for c in cells[:3]):
                return line
    if cells:
        guess = "| " + " | ".join(cells) + " |"
        return guess
    return ""


def _block_text(pack: Dict[str, Any], locator: str) -> str:
    for b in pack.get("blocks") or []:
        if b.get("locator") == locator:
            return b.get("text") or ""
    return ""


# ---- free-text questions -------------------------------------------------- #


def _answer_from_text(question: str, pack: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    terms = _terms(question)
    qn = _norm(question)
    # metadata shortcuts (title / authors / abstract) keep their block locator
    meta_blocks = {
        "title": ("title", ("title", "front"), ("title", "标题", "题目")),
        "authors": ("authors_raw", ("front", "title"), ("authors", "作者")),
        "abstract": ("abstract", ("paragraph", "front"), ("abstract", "摘要")),
    }
    for key, (field, kinds, names) in meta_blocks.items():
        if key in terms or any(n in question.lower() for n in names):
            doc = pack.get("document") or {}
            value = (doc.get("metadata") or {}).get(field) or ""
            if isinstance(value, list):
                value = "; ".join(str(v) for v in value)
            value = util.norm_space(str(value))
            if value:
                for b in pack.get("blocks") or []:
                    if b.get("kind") in kinds and value[:80] and value[:80] in (b.get("text") or ""):
                        return {"question": question, "answer": value, "locator": b.get("locator") or "",
                                "excerpt": b.get("text") or value, "method": "metadata:%s" % key}
    if not terms:
        return None
    best: Optional[Tuple[float, Dict[str, Any], str]] = None
    for b in pack.get("blocks") or []:
        if b.get("kind") not in ("paragraph", "caption", "heading", "reference", "footnote"):
            continue
        text = b.get("text") or ""
        if len(text) < 20:
            continue
        low = util.match_norm(text)
        score = 0.0
        for t in terms:
            if re.search(r"\b%s\b" % re.escape(t), low):
                score += 1.0
        if score <= 0:
            continue
        phrase = " ".join(terms)
        if phrase and phrase in low:
            score += 1.0
        if re.search(r"\b(how many|how much|percentage|percent|number of)\b", qn) and re.search(r"\d", text):
            score += 1.0
        if best is None or score > best[0]:
            best = (score, b, text)
    if best is None or best[0] < max(1.0, min(2.0, len(terms) * 0.4)):
        return None
    score, block, text = best
    sentence = _best_sentence(text, terms, question)
    if not sentence:
        return None
    answer = sentence
    if len(answer) > 500:
        cut = answer[:500]
        cut = cut.rsplit(" ", 1)[0]
        answer = cut
        sentence = cut
    return {"question": question, "answer": answer, "locator": block.get("locator") or "",
            "excerpt": sentence, "method": "text:term-overlap"}


def _best_sentence(text: str, terms: List[str], question: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    best = None
    for sent in sentences:
        sent = sent.strip()
        if len(sent) < 25:
            continue
        low = sent.lower()
        score = sum(1 for t in terms if re.search(r"\b%s\b" % re.escape(t), low))
        if re.search(r"\b(how many|how much|percentage|percent|number of)\b", question.lower()) and re.search(r"\d", sent):
            score += 1
        if best is None or score > best[0]:
            best = (score, sent)
    if best is not None and best[0] > 0:
        return best[1]
    # fall back to the first 300 characters at a word boundary
    if len(text) > 300:
        return text[:300].rsplit(" ", 1)[0]
    return text.strip()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _terms(text: str) -> List[str]:
    terms = []
    for word in WORD_RE.findall(text or ""):
        w = word.lower().strip("-_")
        if len(w) < 3 or w in STOPWORDS:
            continue
        if w not in terms:
            terms.append(w)
    return terms


def _norm(text: str) -> str:
    return util.match_norm(text)


def _number(cell: str) -> Optional[float]:
    if not cell:
        return None
    text = cell.replace("\u2212", "-").replace("−", "-")
    text = text.replace("%", "").replace(",", "")
    m = NUMBER_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _clean_rows(rows: List[List[str]]) -> List[List[str]]:
    out = []
    for row in rows:
        if not isinstance(row, list):
            continue
        cells = [util.norm_space(str(c)) for c in row]
        if any(cells):
            out.append(cells)
    if not out:
        return out
    width = max(len(r) for r in out)
    for r in out:
        r.extend([""] * (width - len(r)))
    return out
