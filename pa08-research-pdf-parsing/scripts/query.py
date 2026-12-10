#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""query.py — token-cheap retrieval over parse_pack.json.

    python3 query.py --parse /app/work/parse outline
    python3 query.py --parse /app/work/parse search "attention mask" --limit 8
    python3 query.py --parse /app/work/parse section p3:b12
    python3 query.py --parse /app/work/parse page 3
    python3 query.py --parse /app/work/parse stats

The agent reads this instead of the whole paper, which keeps every response
inside the 16,384-token limit.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.dont_write_bytecode = True
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pdfkit import util  # noqa: E402


def _load(parse: str) -> Dict[str, Any]:
    path = os.path.join(os.path.abspath(parse), "parse_pack.json")
    if not os.path.exists(path):
        path = os.path.abspath(parse)
    return util.read_json(path, {}) or {}


def _blocks(pack: Dict[str, Any]) -> List[Dict[str, Any]]:
    return list(pack.get("blocks") or [])


def search(pack: Dict[str, Any], query: str, limit: int, context: int) -> List[Dict[str, Any]]:
    terms = [t for t in re.split(r"\s+", query.strip()) if t]
    if not terms:
        return []
    out = []
    for block in _blocks(pack):
        text = block.get("text") or ""
        low = text.lower()
        score = 0
        pos = -1
        for term in terms:
            i = low.find(term.lower())
            if i < 0:
                score = 0
                break
            score += 1
            if pos < 0:
                pos = i
        if score == len(terms) and score > 0:
            snippet = text[max(0, pos - context): pos + context + len(terms[0])]
            out.append({"locator": block.get("locator"), "page": block.get("page"),
                        "kind": block.get("kind"), "snippet": snippet.strip(),
                        "section": block.get("section") or ""})
            if len(out) >= limit:
                break
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Query a parsed PDF without reading the whole paper.")
    parser.add_argument("--parse", default="/app/work/parse")
    parser.add_argument("command", choices=["outline", "search", "section", "page", "stats", "blocks"])
    parser.add_argument("value", nargs="?", default="")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--context", type=int, default=120)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    pack = _load(args.parse)
    doc = pack.get("document") or {}
    if not pack:
        print("no parse_pack.json at %s" % args.parse, file=sys.stderr)
        return 2

    if args.command == "outline":
        print("# %s | %s pages | backend=%s" % (doc.get("metadata", {}).get("title") or "(no title)",
                                               doc.get("n_pages"), (pack.get("backend") or {}).get("name")))
        for sec in doc.get("sections") or []:
            print("%s[%s] %s (level %s)" % ("  " * max(0, int(sec.get("level", 1)) - 1),
                                            sec.get("locator"), sec.get("heading"), sec.get("level")))
        print("\nTables: %d | Figures: %d | Equations: %d | References: %d | Blocks: %d" % (
            len(doc.get("tables") or []), len(doc.get("figures") or []),
            len(doc.get("equations") or []), len(doc.get("references") or []), len(_blocks(pack))))
        return 0

    if args.command == "search":
        hits = search(pack, args.value, args.limit, args.context)
        if args.json:
            print(json.dumps(hits, ensure_ascii=False, indent=2))
        else:
            for h in hits:
                print("[%s] (%s) %s" % (h["locator"], h["kind"], h["snippet"].replace("\n", " ")))
            if not hits:
                print("(no match for %r)" % args.value)
        return 0

    if args.command == "section":
        loc = util.parse_locator(args.value)
        if not loc:
            print("bad locator: %r" % args.value, file=sys.stderr)
            return 2
        block = next((b for b in _blocks(pack) if b.get("locator") == args.value), None)
        if block is None:
            print("locator not found in parse pack: %s" % args.value, file=sys.stderr)
            return 2
        path = block.get("section") or ""
        sec = next((s for s in (doc.get("sections") or []) if s.get("heading") and s.get("heading") in path), None)
        if sec is None:
            print("[%s] %s" % (block.get("locator"), block.get("text")))
            return 0
        print("## %s [%s]" % (sec.get("heading"), sec.get("locator")))
        for para in sec.get("paragraphs") or []:
            print("[%s] %s" % (para.get("locator"), para.get("text")))
        return 0

    if args.command == "page":
        try:
            page = int(args.value)
        except ValueError:
            print("page number required", file=sys.stderr)
            return 2
        for b in _blocks(pack):
            if b.get("page") == page:
                print("[%s] (%s) %s" % (b.get("locator"), b.get("kind"), b.get("text")))
        return 0

    if args.command == "blocks":
        for b in _blocks(pack):
            print("[%s] (%s) %s" % (b.get("locator"), b.get("kind"), (b.get("text") or "")[:100]))
        return 0

    stats = doc.get("stats") or {}
    stats["degradations"] = pack.get("degradations") or []
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
