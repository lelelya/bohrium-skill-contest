# -*- coding: utf-8 -*-
"""reader — turn whatever the case ships into one stream of paragraphs.

The runtime tells us only that material is "provided according to the topic". For this
challenge the reviewed input is *paper text*, and the only locator the task allows is the
organizer's JATS paragraph id (never a PDF page). So every reader here produces the same
record regardless of format:

    Paragraph(source_id, paragraph_id, section, text, norm, offsets, locator_kind, kind, order)

`text` is kept verbatim (quotes must be substrings of it); `norm` is whitespace-collapsed
with an offset map back to `text`, so a match found on `norm` can always report the exact
verbatim span. Nothing here guesses: unknown shapes are reported, not guessed.
"""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Iterable

WS = " \t\r\n\u00a0\u2009\u202f\u200b"
ABBREV = {
    "al", "e.g", "i.e", "fig", "figs", "eq", "ref", "refs", "vs", "approx", "ca", "cf", "no",
    "dr", "prof", "st", "min", "max", "resp", "suppl", "tab", "sec", "vol", "pp", "ed", "eds",
}

# text-ish fields a paragraph record may use, longest-key first so "paragraph_text" wins
TEXT_KEYS = (
    "paragraph_text", "paragraph", "paragraphs_text", "text", "content", "body", "raw_text",
    "sentence_text", "passage", "para", "value", "sentences",
)
PID_KEYS = (
    "paragraph_id", "para_id", "paragraphId", "pid", "jats_id", "xml_id", "anchor", "p_id",
    "block_id", "section_paragraph_id", "id", "key",
)
SOURCE_KEYS = (
    "source_id", "sourceid", "source", "paper_id", "paperid", "doc_id", "docid",
    "document_id", "article_id", "pmcid", "pmid", "doi", "file", "filename",
)
SECTION_KEYS = ("section", "section_title", "section_path", "sec", "chapter", "heading", "title")
ROLE_KEYS = ("role", "kind", "material_type", "paper_role", "material", "type")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def norm_ws(text: str) -> tuple[str, list[int]]:
    """Collapse whitespace; return (normalised, offsets) with offsets[i] -> index in text."""
    out: list[str] = []
    offsets: list[int] = []
    prev_space = False
    for i, ch in enumerate(text):
        if ch in WS:
            if not out or prev_space:
                continue
            out.append(" ")
            offsets.append(i)
            prev_space = True
        else:
            out.append(ch)
            offsets.append(i)
            prev_space = False
    while out and out[-1] == " ":
        out.pop()
        offsets.pop()
    return "".join(out), offsets


def initials_match(acronym: str, words: Iterable[str]) -> bool:
    """Schwartz-Hearst style: acronym letters appear in order in the words' initials."""
    letters = [c for c in acronym.lower() if c.isalnum()]
    if not letters:
        return False
    words = [w for w in words]
    if len(words) < 2:
        return False
    wi = 0
    li = 0
    while li < len(letters) and wi < len(words):
        word = re.sub(r"[^a-z0-9]", "", words[wi].lower())
        if not word:
            wi += 1
            continue
        if word[0] == letters[li]:
            li += 1
        wi += 1
    return li == len(letters)


@dataclass
class Paragraph:
    source_id: str
    paragraph_id: str
    text: str
    section: str = "unknown"
    section_title: str = ""
    locator_kind: str = "jats_paragraph_id"
    kind: str = "body"
    order: int = 0
    _norm: str = ""
    _offsets: list[int] = field(default_factory=list)

    @property
    def norm(self) -> str:
        if not self._norm:
            self._norm, self._offsets = norm_ws(self.text)
        return self._norm

    @property
    def offsets(self) -> list[int]:
        if not self._offsets:
            self._norm, self._offsets = norm_ws(self.text)
        return self._offsets

    def span(self, start: int, end: int) -> tuple[int, int]:
        """norm [start,end) -> verbatim [start,end) in self.text."""
        offsets = self.offsets
        if not offsets or start >= len(offsets):
            return (0, 0)
        s = offsets[max(0, start)]
        e = offsets[min(len(offsets) - 1, max(start, end - 1))] + 1
        return (s, max(s, e))

    def verbatim(self, start: int, end: int) -> str:
        s, e = self.span(start, end)
        return self.text[s:e]


def sentences(para: Paragraph) -> list[tuple[int, int]]:
    """Sentence spans on the normalised text; decimals and abbreviations are respected."""
    text = para.norm
    spans: list[tuple[int, int]] = []
    start = 0
    for m in re.finditer(r"[.!?][\"')\]]?\s+", text):
        cut = m.start()
        before = text[start:cut]
        tail = re.search(r"([A-Za-z.]+)$", before)
        word = tail.group(1).lower() if tail else ""
        if word in ABBREV or word.rstrip(".") in ABBREV:
            continue
        if re.search(r"\d$", text[max(0, cut - 1):cut]) and re.match(r"\d", text[m.end():m.end() + 1] or ""):
            continue
        spans.append((start, cut + len(m.group(0).rstrip())))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return [(s, e) for s, e in spans if e - s > 0]


# --------------------------------------------------------------------------- #
# section naming
# --------------------------------------------------------------------------- #

def classify_section(title: str, section_map: dict[str, list[str]]) -> str:
    low = re.sub(r"[\d.\s]+$", "", (title or "").strip().lower())
    low = re.sub(r"^[\d.\s]+", "", low)
    if not low:
        return "unknown"
    for canonical, names in section_map.items():
        for name in names:
            if low == name or low.startswith(name):
                return canonical
    return "other"


def clean_title(title: str) -> str:
    return re.sub(r"\s+", " ", (title or "")).strip()[:160]


# --------------------------------------------------------------------------- #
# XML (JATS / TEI / generic)
# --------------------------------------------------------------------------- #

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def xml_paragraphs(xml_text: str, source_id: str, section_map: dict[str, list[str]]) -> tuple[list[Paragraph], dict]:
    """Parse JATS/TEI/generic XML. Returns (paragraphs, metadata)."""
    meta: dict[str, Any] = {"parser": "xml", "format": "unknown"}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"XML parse error: {exc}") from exc
    root_tag = _local(root.tag)
    if root_tag in {"article", "article-set"}:
        meta["format"] = "jats"
    elif root_tag == "tei":
        meta["format"] = "tei"
    else:
        meta["format"] = f"generic:{root_tag}"

    # ---- metadata (JATS front matter) ----
    for elem in root.iter():
        tag = _local(elem.tag)
        if tag == "article-id" and not meta.get("doi"):
            kind = (elem.get("pub-id-type") or "").lower()
            val = (elem.text or "").strip()
            if val:
                meta.setdefault("identifiers", {})[kind or "unknown"] = val
        elif tag == "article-title" and not meta.get("title"):
            meta["title"] = clean_title("".join(elem.itertext()))
        elif tag == "journal-title" and not meta.get("journal"):
            meta["journal"] = clean_title("".join(elem.itertext()))
        elif tag == "contrib" and elem.get("contrib-type") in (None, "author"):
            name = " ".join("".join(n.itertext()) for n in elem.iter() if _local(n.tag) in {"surname", "given-names"})
            name = re.sub(r"\s+", " ", name).strip()
            if name:
                meta.setdefault("authors", [])
                if name not in meta["authors"]:
                    meta["authors"].append(name)
        elif tag == "license" and not meta.get("license"):
            meta["license"] = clean_title("".join(elem.itertext()))[:200]
            href = elem.get("{http://www.w3.org/1999/xlink}href") or elem.get("href")
            if href:
                meta["license_url"] = href
        elif tag == "pub-date" and not meta.get("year"):
            for child in elem.iter():
                if _local(child.tag) == "year" and (child.text or "").strip()[:4].isdigit():
                    meta["year"] = (child.text or "").strip()[:4]
                    break
        elif tag == "abstract" and not meta.get("abstract"):
            meta["abstract"] = re.sub(r"\s+", " ", "".join(elem.itertext())).strip()[:4000]
    if meta.get("identifiers"):
        meta["doi"] = meta["identifiers"].get("doi") or meta.get("doi")
    meta.setdefault("doi", None)

    # ---- body paragraphs, section-aware, references/back matter excluded ----
    paras: list[Paragraph] = []
    skip_tags = {"back", "ref-list", "ref-list-div", "fn-group", "ack", "author-notes",
                 "table-wrap-foot", "product", "permissions", "funding-group", "editor-notes"}
    pid_seen: dict[str, int] = {}

    def add_para(elem: ET.Element, section: str, title: str, kind: str = "body") -> None:
        text = re.sub(r"[ \t]+", " ", "".join(elem.itertext()))
        text = text.strip()
        if len(text) < 20:
            return
        pid = (elem.get("id") or "").strip()
        if pid:
            locator_kind = "jats_paragraph_id"
        else:
            pid = f"auto-{section}-{len(paras) + 1:04d}"
            locator_kind = "generated_paragraph_index"
        if pid in pid_seen:
            pid_seen[pid] += 1
            pid = f"{pid}#{pid_seen[pid]}"
        else:
            pid_seen[pid] = 1
        paras.append(Paragraph(source_id=source_id, paragraph_id=pid, text=text,
                               section=section, section_title=title,
                               locator_kind=locator_kind, kind=kind, order=len(paras)))

    def walk(elem: ET.Element, section: str, title: str, depth: int = 0) -> None:
        for child in list(elem):
            tag = _local(child.tag)
            if tag in skip_tags:
                continue
            if tag == "sec":
                sub_title = ""
                for grand in list(child):
                    if _local(grand.tag) == "title":
                        sub_title = clean_title("".join(grand.itertext()))
                        break
                walk(child, classify_section(sub_title, section_map) if sub_title else section,
                     sub_title or title, depth + 1)
                continue
            if tag == "p":
                add_para(child, section, title)
                continue
            if tag in {"table-wrap", "fig"}:
                caps = [c for c in child.iter() if _local(c.tag) in {"caption", "title", "label"}]
                if caps:
                    text = re.sub(r"\s+", " ", " ".join("".join(c.itertext()) for c in caps)).strip()
                    if len(text) >= 30:
                        pid = (child.get("id") or f"cap-{len(paras) + 1:04d}").strip()
                        paras.append(Paragraph(source_id=source_id, paragraph_id=pid, text=text,
                                               section=section, section_title=title,
                                               locator_kind="jats_paragraph_id" if child.get("id") else "generated_paragraph_index",
                                               kind=f"{tag}_caption", order=len(paras)))
                continue
            if tag in {"disp-formula", "graphic", "inline-graphic", "media", "supplementary-material"}:
                continue
            walk(child, section, title, depth + 1)

    if meta["format"] == "jats":
        body = next((e for e in root.iter() if _local(e.tag) == "body"), None)
        abstract = next((e for e in root.iter() if _local(e.tag) == "abstract"), None)
        if abstract is not None:
            for i, elem in enumerate([e for e in abstract.iter() if _local(e.tag) == "p"] or [abstract]):
                add_para(elem, "abstract", "Abstract")
        if body is not None:
            walk(body, "body", "")
        else:
            walk(root, "body", "")
        if not paras:  # unusual JATS shape: fall back to any p anywhere
            for elem in root.iter():
                if _local(elem.tag) == "p":
                    add_para(elem, "body", "")
    elif meta["format"] == "tei":
        body = next((e for e in root.iter() if _local(e.tag) == "body"), root)
        for div in body.iter():
            if _local(div.tag) in {"div", "section"}:
                head = next((e for e in list(div) if _local(e.tag) in {"head", "title"}), None)
                title = clean_title("".join(head.itertext())) if head is not None else ""
                for elem in list(div):
                    if _local(elem.tag) in {"p", "ab"}:
                        add_para(elem, classify_section(title, section_map) if title else "body", title)
    else:
        for elem in root.iter():
            if _local(elem.tag) in {"p", "para", "paragraph", "section"}:
                add_para(elem, "body", "")
    return [p for p in paras if p.text.strip()], meta


# --------------------------------------------------------------------------- #
# JSON (material.json / primary-material.json / secondary-material.json / any index)
# --------------------------------------------------------------------------- #

def _looks_like_id(value: str) -> bool:
    return bool(value) and len(value) <= 120 and "\n" not in value and len(value.split()) <= 8


def _record_text(rec: dict) -> str:
    for key in TEXT_KEYS:
        val = rec.get(key)
        if isinstance(val, str) and len(val.strip()) >= 20:
            return val
        if isinstance(val, list) and val and all(isinstance(v, str) for v in val):
            joined = " ".join(v for v in val if v)
            if len(joined.strip()) >= 20:
                return joined
    return ""


def _record_pid(rec: dict) -> str:
    for key in PID_KEYS:
        val = rec.get(key)
        if isinstance(val, (str, int)) and str(val).strip() and _looks_like_id(str(val)):
            return str(val).strip()
    return ""


def _record_source(rec: dict) -> str:
    for key in SOURCE_KEYS:
        val = rec.get(key)
        if isinstance(val, (str, int)) and str(val).strip() and _looks_like_id(str(val)):
            return str(val).strip()
    return ""


def _record_section(rec: dict) -> str:
    for key in SECTION_KEYS:
        val = rec.get(key)
        if isinstance(val, str) and val.strip() and len(val) <= 200:
            return val.strip()
    return ""


def json_paragraphs(obj: Any, source_id: str, section_map: dict[str, list[str]],
                    inherited_source: str = "") -> tuple[list[Paragraph], dict]:
    """Walk an unknown JSON document and pull out paragraph-like records.

    Source grouping comes from a record field when present, otherwise from the nearest
    ancestor key that names a paper (primary/secondary/…), otherwise from the caller.
    """
    paras: list[Paragraph] = []
    meta: dict[str, Any] = {"parser": "json", "shape": "unknown", "records": 0, "manifest_entries": []}
    seen_hash: dict[tuple[str, str], int] = {}
    root_sources: dict[str, int] = {}

    def is_manifest_entry(d: dict) -> bool:
        keys = {k.lower() for k in d}
        has_meta = bool(keys & {"doi", "title", "authors", "license", "license_url", "sha256", "url", "pmcid", "pmid"})
        has_text = bool(_record_text(d))
        return has_meta and not has_text

    def visit(node: Any, ctx_source: str, ctx_section: str, path: str, depth: int) -> None:
        if depth > 12:
            return
        if isinstance(node, list):
            for i, item in enumerate(node):
                visit(item, ctx_source, ctx_section, f"{path}[{i}]", depth + 1)
            return
        if not isinstance(node, dict):
            return
        text = _record_text(node)
        if text:
            rec_source = _record_source(node) or ctx_source or source_id
            rec_section = _record_section(node) or ctx_section or "body"
            pid = _record_pid(node)
            locator_kind = "jats_paragraph_id" if pid else "generated_paragraph_index"
            if not pid:
                pid = f"auto-{sha(text)}"
            key = (rec_source, hashlib.sha256(text.strip().encode("utf-8", "replace")).hexdigest())
            if key in seen_hash:
                return
            seen_hash[key] = 1
            paras.append(Paragraph(
                source_id=rec_source, paragraph_id=pid, text=text.strip(),
                section=classify_section(rec_section, section_map),
                section_title=clean_title(rec_section), locator_kind=locator_kind,
                kind=str(node.get("kind") or node.get("type") or "body")[:40] if isinstance(node.get("kind") or node.get("type"), str) else "body",
                order=len(paras)))
            meta["records"] += 1
            return
        if is_manifest_entry(node):
            meta["manifest_entries"].append(dict(node))
            return
        for key, value in node.items():
            low = str(key).lower()
            child_source = ctx_source
            if low in {"primary", "primary_material", "primary-paper", "paper1", "paper_1", "first", "original"}:
                child_source = ctx_source or "primary"
            elif low in {"secondary", "secondary_material", "secondary-paper", "paper2", "paper_2", "second", "new"}:
                child_source = ctx_source or "secondary"
            elif low in {"sources", "papers", "documents", "materials", "articles", "items", "paragraphs", "data", "content", "body"}:
                child_source = ctx_source
            child_section = ctx_section
            if low in {"section", "sections"}:
                child_section = ctx_section
            visit(value, child_source, child_section, f"{path}.{key}", depth + 1)

    visit(obj, inherited_source, "", "$", 0)
    if isinstance(obj, dict):
        meta["shape"] = "object"
        if any(k.lower() in {"paragraphs", "materials", "sources", "papers", "documents"} for k in obj):
            meta["shape"] = "object-with-paper-keys"
    elif isinstance(obj, list):
        meta["shape"] = "list"
    meta["root_source_keys"] = root_sources
    return paras, meta


# --------------------------------------------------------------------------- #
# plain text
# --------------------------------------------------------------------------- #

def text_paragraphs(text: str, source_id: str, section_map: dict[str, list[str]]) -> tuple[list[Paragraph], dict]:
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) <= 1:
        blocks = [b.strip() for b in text.splitlines() if len(b.strip()) > 40]
    paras: list[Paragraph] = []
    section = "body"
    for block in blocks:
        if len(block) < 40:
            if re.match(r"^[A-Z][A-Za-z0-9 ,:&/-]{2,60}$", block):
                section = classify_section(block, section_map)
            continue
        paras.append(Paragraph(source_id=source_id, paragraph_id=f"auto-{len(paras) + 1:04d}",
                               text=block, section=section, section_title="",
                               locator_kind="generated_paragraph_index", order=len(paras)))
    return paras, {"parser": "text", "format": "plain"}
