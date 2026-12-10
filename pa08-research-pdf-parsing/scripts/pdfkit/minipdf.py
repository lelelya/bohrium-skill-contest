# -*- coding: utf-8 -*-
"""minipdf — a self-contained PDF text/structure extractor (standard library).

Why this exists: the evaluation image's third-party PDF libraries are unknown
(the image's `resources.yaml` is not published).  This module is the guaranteed
fallback: no imports outside the Python standard library, so the skill can still
produce page text, reading order and locators on a bare image.

Scope and honesty:
  * xref tables, xref streams, object streams, Flate/ASCIIHex/ASCII85/RunLength
    filters, PNG/TIFF predictors;
  * Type1/TrueType/Type3 simple fonts with ToUnicode or a standard encoding, and
    Type0 composite fonts with ToUnicode;
  * page text runs with baselines, thin rules and raster image bboxes;
  * unsupported: encryption (reported, never guessed), LZW, exotic filters,
    rotated pages are handled approximately and flagged.
"""
from __future__ import annotations

import math
import re
import zlib
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .model import Document, Image, Page, Rule, Run

VERSION = "1.0.0"

WHITESPACE = b"\x00\t\n\r\f "
DELIMS = b"()<>[]{}/%"


class PDFError(Exception):
    pass


class EncryptedPDF(PDFError):
    pass


class Name:
    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return "/" + self.name


class Ref:
    __slots__ = ("num", "gen")

    def __init__(self, num: int, gen: int):
        self.num = num
        self.gen = gen

    def __repr__(self) -> str:
        return "%d %d R" % (self.num, self.gen)


class Stream:
    __slots__ = ("dict", "data", "pdf")

    def __init__(self, d: Dict[str, Any], data: bytes, pdf: Optional["PDFDocument"] = None):
        self.dict = d
        self.data = data
        self.pdf = pdf

    def decoded(self) -> bytes:
        filters = self.dict.get("/Filter")
        params = self.dict.get("/DecodeParms") or self.dict.get("/DecodeParams")
        if filters is None:
            return self.data
        if isinstance(filters, Name):
            filters = [filters]
        if isinstance(params, dict) or params is None:
            params = [params] * len(filters) if filters else []
        data = self.data
        for i, f in enumerate(filters):
            p = params[i] if i < len(params) else None
            if isinstance(p, list):
                p = p[0] if p else None
            name = f.name if isinstance(f, Name) else str(f)
            data = _apply_filter(name, data, self.pdf, p)
        return data


def _apply_filter(name: str, data: bytes, pdf: Any, params: Any) -> bytes:
    if name in ("FlateDecode", "Fl"):
        try:
            out = zlib.decompress(data)
        except zlib.error:
            try:
                out = zlib.decompressobj().decompress(data)
            except zlib.error as exc:
                raise PDFError("FlateDecode failed: %s" % exc)
        return _predict(out, pdf, params)
    if name in ("ASCIIHexDecode", "AHx"):
        clean = re.sub(rb"\s+", b"", data.split(b">")[0])
        if len(clean) % 2:
            clean += b"0"
        return bytes.fromhex(clean.decode("ascii"))
    if name in ("ASCII85Decode", "A85"):
        return _ascii85(data)
    if name in ("RunLengthDecode", "RL"):
        out = bytearray()
        i = 0
        while i < len(data):
            n = data[i]
            i += 1
            if n == 128:
                break
            if n < 128:
                out.extend(data[i:i + n + 1])
                i += n + 1
            else:
                out.extend(bytes([data[i]]) * (257 - n))
                i += 1
        return bytes(out)
    raise PDFError("unsupported filter %s" % name)


def _ascii85(data: bytes) -> bytes:
    data = data.strip()
    if data.startswith(b"<~"):
        data = data[2:]
    end = data.find(b"~>")
    if end >= 0:
        data = data[:end]
    data = re.sub(rb"\s+", b"", data)
    out = bytearray()
    group = []
    for ch in data:
        if ch == ord("z") and not group:
            out.extend(b"\x00\x00\x00\x00")
            continue
        if ch < 33 or ch > 117:
            continue
        group.append(ch - 33)
        if len(group) == 5:
            value = 0
            for g in group:
                value = value * 85 + g
            out.extend(value.to_bytes(4, "big"))
            group = []
    if group:
        pad = 5 - len(group)
        value = 0
        for g in group + [84] * pad:
            value = value * 85 + g
        out.extend(value.to_bytes(4, "big")[:4 - pad])
    return bytes(out)


def _predict(data: bytes, pdf: Any, params: Any) -> bytes:
    if not isinstance(params, dict):
        return data
    predictor = _resolve(pdf, params.get("/Predictor", 0))
    if not predictor or int(predictor) <= 1:
        return data
    colors = int(_resolve(pdf, params.get("/Colors", 1)) or 1)
    bpc = int(_resolve(pdf, params.get("/BitsPerComponent", 8)) or 8)
    columns = int(_resolve(pdf, params.get("/Columns", 1)) or 1)
    bpp = max(1, (colors * bpc + 7) // 8)
    row_len = (colors * bpc * columns + 7) // 8
    if int(predictor) == 2:
        if bpc != 8:
            return data
        out = bytearray()
        prev = bytearray(row_len)
        for start in range(0, len(data), row_len):
            row = bytearray(data[start:start + row_len])
            for i in range(bpp, len(row)):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
            out.extend(row)
            prev = row
        return bytes(out)
    out = bytearray()
    prev = bytearray(row_len)
    stride = row_len + 1
    for start in range(0, len(data) - stride + 1, stride):
        ft = data[start]
        row = bytearray(data[start + 1:start + stride])
        if ft == 1:
            for i in range(bpp, row_len):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ft == 2:
            for i in range(row_len):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(row_len):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(row_len):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out.extend(row)
        prev = row
    return bytes(out)


# --------------------------------------------------------------------------- #
# object reader
# --------------------------------------------------------------------------- #


class Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos

    def skip(self) -> None:
        data = self.data
        n = len(data)
        while self.pos < n:
            ch = data[self.pos]
            if ch in WHITESPACE:
                self.pos += 1
            elif ch == 0x25:  # %
                while self.pos < n and data[self.pos] not in b"\r\n":
                    self.pos += 1
            else:
                return

    def peek(self, n: int = 1) -> bytes:
        return self.data[self.pos:self.pos + n]

    def token(self) -> Any:
        self.skip()
        data = self.data
        if self.pos >= len(data):
            return None
        ch = data[self.pos]
        if ch == 0x2F:  # /
            self.pos += 1
            start = self.pos
            while self.pos < len(data) and data[self.pos] not in WHITESPACE and data[self.pos] not in DELIMS:
                self.pos += 1
            raw = data[start:self.pos]
            return Name(_decode_name(raw))
        if ch == 0x28:
            return self.literal_string()
        if ch == 0x3C:
            if self.peek(2) == b"<<":
                self.pos += 2
                return self.dict()
            return self.hex_string()
        if ch == 0x5B:
            self.pos += 1
            return self.array()
        if ch == 0x5D or ch == 0x3E:
            if ch == 0x3E and self.peek(2) == b">>":
                self.pos += 2
                return ">>"
            self.pos += 1
            return chr(ch)
        if ch in b"+-.0123456789":
            return self.number_or_ref()
        start = self.pos
        while self.pos < len(data) and data[self.pos] not in WHITESPACE and data[self.pos] not in DELIMS:
            self.pos += 1
        word = data[start:self.pos]
        if word == b"true":
            return True
        if word == b"false":
            return False
        if word == b"null":
            return None
        return word.decode("latin-1")

    def number_or_ref(self) -> Any:
        start = self.pos
        data = self.data
        while self.pos < len(data) and data[self.pos] in b"+-.0123456789eE":
            self.pos += 1
        raw = data[start:self.pos].decode("latin-1")
        save = self.pos
        try:
            first = float(raw) if ("." in raw or "e" in raw.lower()) else int(raw)
        except ValueError:
            self.pos = save
            return 0
        if isinstance(first, int):
            self.skip()
            p2 = self.pos
            second = None
            if self.pos < len(data) and data[self.pos] in b"0123456789":
                s2 = self.pos
                while self.pos < len(data) and data[self.pos] in b"0123456789":
                    self.pos += 1
                try:
                    second = int(data[s2:self.pos])
                except ValueError:
                    second = None
                if second is not None:
                    self.skip()
                    if self.peek(1) == b"R":
                        self.pos += 1
                        return Ref(first, second)
            self.pos = p2
            return first
        return first

    def literal_string(self) -> bytes:
        data = self.data
        self.pos += 1
        depth = 1
        out = bytearray()
        while self.pos < len(data):
            ch = data[self.pos]
            self.pos += 1
            if ch == 0x5C:  # backslash
                if self.pos >= len(data):
                    break
                nxt = data[self.pos]
                self.pos += 1
                if nxt in b"nrtbf":
                    out.append({0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}[nxt])
                elif nxt in b"01234567":
                    digits = bytes([nxt])
                    for _ in range(2):
                        if self.pos < len(data) and data[self.pos] in b"01234567":
                            digits += bytes([data[self.pos]])
                            self.pos += 1
                        else:
                            break
                    out.append(int(digits, 8) & 0xFF)
                elif nxt == 0x0A:
                    pass
                elif nxt == 0x0D:
                    if self.pos < len(data) and data[self.pos] == 0x0A:
                        self.pos += 1
                else:
                    out.append(nxt)
            elif ch == 0x28:
                depth += 1
                out.append(ch)
            elif ch == 0x29:
                depth -= 1
                if depth == 0:
                    break
                out.append(ch)
            else:
                out.append(ch)
        return bytes(out)

    def hex_string(self) -> bytes:
        data = self.data
        self.pos += 1
        end = data.find(b">", self.pos)
        if end < 0:
            end = len(data)
        raw = re.sub(rb"\s+", b"", data[self.pos:end])
        self.pos = end + 1
        if len(raw) % 2:
            raw += b"0"
        try:
            return bytes.fromhex(raw.decode("ascii"))
        except ValueError:
            return b""

    def array(self) -> List[Any]:
        out = []
        while True:
            self.skip()
            if self.pos >= len(self.data):
                break
            if self.data[self.pos] == 0x5D:
                self.pos += 1
                break
            value = self.parse_value()
            if value == ">>":
                continue
            out.append(value)
        return out

    def dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        while True:
            self.skip()
            if self.pos >= len(self.data):
                break
            if self.peek(2) == b">>":
                self.pos += 2
                break
            key = self.token()
            if not isinstance(key, Name):
                if key is None:
                    break
                continue
            value = self.parse_value()
            out["/" + key.name] = value
        return out

    def parse_value(self) -> Any:
        value = self.token()
        if value == ">>":
            return value
        return value


def _decode_name(raw: bytes) -> str:
    out = bytearray()
    i = 0
    while i < len(raw):
        if raw[i] == 0x23 and i + 2 < len(raw):
            try:
                out.append(int(raw[i + 1:i + 3], 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(raw[i])
        i += 1
    return out.decode("latin-1")


# --------------------------------------------------------------------------- #
# document
# --------------------------------------------------------------------------- #


def _resolve(pdf: Any, value: Any, depth: int = 0) -> Any:
    if isinstance(value, Ref) and pdf is not None and depth < 32:
        return pdf.resolve(value)
    return value


class PDFDocument:
    def __init__(self, data: bytes):
        self.data = data
        self.offsets: Dict[int, Tuple[int, int]] = {}
        self.compressed: Dict[int, Tuple[int, int, int]] = {}
        self.trailer: Dict[str, Any] = {}
        self.cache: Dict[int, Any] = {}
        self.objstm_cache: Dict[int, Dict[int, Any]] = {}
        self._load_xref()
        if "/Encrypt" in self.trailer:
            raise EncryptedPDF("PDF is encrypted (standard security handler)")
        root = _resolve(self, self.trailer.get("/Root"))
        if not isinstance(root, dict):
            root = self._scan_root()
        self.root = root if isinstance(root, dict) else {}
        self.warnings: List[str] = []

    # ---- xref --------------------------------------------------------- #
    def _load_xref(self) -> None:
        data = self.data
        idx = data.rfind(b"startxref")
        offsets: List[int] = []
        if idx >= 0:
            m = re.match(rb"startxref\s+(\d+)", data[idx:])
            if m:
                offsets.append(int(m.group(1)))
        seen = set()
        trailers: List[Dict[str, Any]] = []
        for start in offsets:
            offset = start
            guard = 0
            while offset is not None and offset not in seen and 0 <= offset < len(data) and guard < 64:
                seen.add(offset)
                guard += 1
                try:
                    trailer, kind = self._read_xref_at(offset)
                except Exception:
                    break
                if trailer is None:
                    break
                trailers.append(trailer)
                prev = trailer.get("/Prev")
                offset = int(prev) if isinstance(prev, (int, float)) else None
        if trailers:
            merged: Dict[str, Any] = {}
            for t in reversed(trailers):
                merged.update(t)
            self.trailer = {k: v for k, v in merged.items() if v is not None}
        if not self.offsets and not self.compressed:
            self._scan_objects()
        if not self.trailer.get("/Root"):
            self._scan_trailer()

    def _read_xref_at(self, offset: int) -> Tuple[Optional[Dict[str, Any]], str]:
        data = self.data
        while offset < len(data) and data[offset] in WHITESPACE:
            offset += 1
        if data[offset:offset + 4] == b"xref":
            reader = Reader(data, offset + 4)
            while True:
                reader.skip()
                if data[reader.pos:reader.pos + 7] == b"trailer":
                    reader.pos += 7
                    trailer = reader.parse_value()
                    return trailer if isinstance(trailer, dict) else None, "table"
                m = re.match(rb"(\d+)\s+(\d+)", data[reader.pos:])
                if not m:
                    return None, "table"
                start = int(m.group(1))
                count = int(m.group(2))
                reader.pos += m.end()
                for i in range(count):
                    reader.skip()
                    line = data[reader.pos:reader.pos + 20]
                    parts = line.split()
                    if len(parts) < 3:
                        reader.pos += 1
                        continue
                    try:
                        off, gen = int(parts[0]), int(parts[1])
                    except ValueError:
                        reader.pos += 20
                        continue
                    if parts[2] == b"n":
                        self.offsets[start + i] = (off, gen)
                    reader.pos += 20
        # xref stream
        obj = self._parse_indirect_at(offset)
        if obj is None:
            return None, "none"
        num, stream = obj
        if not isinstance(stream, Stream) or _name(stream.dict.get("/Type")) != "XRef":
            return None, "none"
        self._read_xref_stream(stream)
        return stream.dict, "stream"

    def _read_xref_stream(self, stream: Stream) -> None:
        dict_ = stream.dict
        widths = [_int(_resolve(self, w)) for w in (dict_.get("/W") or [])]
        if len(widths) < 3:
            return
        index = dict_.get("/Index") or [_int(dict_.get("/Size", 0)), 1]
        index = [_int(_resolve(self, v)) for v in index]
        data = stream.decoded()
        pos = 0
        for j in range(0, len(index) - 1, 2):
            start, count = index[j], index[j + 1]
            for i in range(count):
                fields = []
                for w in widths:
                    if w == 0:
                        fields.append(0)
                    else:
                        fields.append(int.from_bytes(data[pos:pos + w], "big"))
                        pos += w
                if len(fields) < 3:
                    break
                typ = fields[0] if widths[0] != 0 else 1
                if typ == 1:
                    self.offsets[start + i] = (fields[1], fields[2])
                elif typ == 2:
                    self.compressed[start + i] = (fields[1], fields[2], 0)
                elif typ == 0:
                    pass

    def _scan_objects(self) -> None:
        data = self.data
        for m in re.finditer(rb"(?m)(\d{1,10})\s+(\d{1,5})\s+obj\b", data):
            try:
                self.offsets.setdefault(int(m.group(1)), (m.start(), int(m.group(2))))
            except ValueError:
                continue

    def _scan_trailer(self) -> None:
        data = self.data
        for m in re.finditer(rb"trailer", data):
            try:
                reader = Reader(data, m.end())
                trailer = reader.parse_value()
                if isinstance(trailer, dict) and "/Root" in trailer:
                    self.trailer.update({k: v for k, v in trailer.items() if v is not None})
            except Exception:
                continue
        if not self.trailer.get("/Root"):
            for num in sorted(self.offsets):
                try:
                    obj = self.resolve(Ref(num, 0))
                except Exception:
                    continue
                if isinstance(obj, dict) and _name(obj.get("/Type")) == "Catalog":
                    self.trailer["/Root"] = Ref(num, 0)
                    break

    def _scan_root(self) -> Dict[str, Any]:
        self._scan_trailer()
        root = _resolve(self, self.trailer.get("/Root"))
        return root if isinstance(root, dict) else {}

    # ---- objects ------------------------------------------------------ #
    def _parse_indirect_at(self, offset: int) -> Optional[Tuple[int, Any]]:
        data = self.data
        reader = Reader(data, offset)
        num = reader.parse_value()
        gen = reader.parse_value()
        kw = reader.parse_value()
        if not isinstance(num, int) or not isinstance(gen, int) or kw != "obj":
            return None
        value = self._parse_object_with_stream(reader, num)
        return num, value

    def _parse_object_with_stream(self, reader: Reader, num: int) -> Any:
        value = reader.parse_value()
        if isinstance(value, dict):
            save = reader.pos
            reader.skip()
            if reader.data[reader.pos:reader.pos + 6] == b"stream":
                reader.pos += 6
                if reader.data[reader.pos:reader.pos + 2] == b"\r\n":
                    reader.pos += 2
                elif reader.data[reader.pos:reader.pos + 1] in (b"\n", b"\r"):
                    reader.pos += 1
                length = _resolve(self, value.get("/Length"))
                start = reader.pos
                if isinstance(length, int) and 0 <= length <= len(reader.data) - start:
                    raw = reader.data[start:start + length]
                    endpos = reader.data.find(b"endstream", start + length)
                else:
                    endpos = reader.data.find(b"endstream", start)
                    if endpos < 0:
                        endpos = len(reader.data)
                    raw = reader.data[start:endpos]
                if endpos < 0:
                    endpos = len(reader.data)
                reader.pos = min(len(reader.data), endpos + 9)
                return Stream(value, raw, self)
            reader.pos = save
        return value

    def resolve(self, ref: Ref) -> Any:
        if ref.num in self.cache:
            return self.cache[ref.num]
        self.cache[ref.num] = None
        value = None
        if ref.num in self.offsets:
            offset, _gen = self.offsets[ref.num]
            try:
                parsed = self._parse_indirect_at(offset)
                value = parsed[1] if parsed else None
            except Exception:
                value = None
        elif ref.num in self.compressed:
            value = self._from_objstm(*self.compressed[ref.num])
        self.cache[ref.num] = value
        return value

    def _from_objstm(self, stm_num: int, index: int, _unused: int = 0) -> Any:
        if stm_num not in self.objstm_cache:
            self.objstm_cache[stm_num] = {}
            stm = self.resolve(Ref(stm_num, 0))
            if isinstance(stm, Stream):
                try:
                    data = stm.decoded()
                    n = _int(_resolve(self, stm.dict.get("/N", 0)))
                    first = _int(_resolve(self, stm.dict.get("/First", 0)))
                    head = data[:first].split()
                    pairs = [(int(head[i]), int(head[i + 1])) for i in range(0, min(len(head) - 1, n * 2), 2)]
                    for pos, (obj_num, rel) in enumerate(pairs):
                        reader = Reader(data, first + rel)
                        self.objstm_cache[stm_num][obj_num] = reader.parse_value()
                        self._objstm_order = getattr(self, "_objstm_order", {})
                        self._objstm_order[(stm_num, pos)] = obj_num
                except Exception:
                    pass
        objects = self.objstm_cache[stm_num]
        obj_num = getattr(self, "_objstm_order", {}).get((stm_num, index))
        if obj_num is not None and obj_num in objects:
            return objects[obj_num]
        return objects.get(stm_num)

    # ---- pages -------------------------------------------------------- #
    def pages(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []

        def walk(node: Any, inherited: Dict[str, Any], depth: int = 0) -> None:
            if depth > 64:
                return
            node = _resolve(self, node)
            if not isinstance(node, dict):
                return
            typ = _name(node.get("/Type"))
            if typ == "Page":
                page = dict(inherited)
                page.update({k: v for k, v in node.items() if v is not None})
                out.append(page)
                return
            kids = _resolve(self, node.get("/Kids"))
            if not isinstance(kids, list):
                return
            for key in ("/Resources", "/MediaBox", "/CropBox", "/Rotate"):
                if key in node:
                    inherited[key] = node[key]
            for kid in kids:
                walk(kid, dict(inherited), depth + 1)

        pages_node = _resolve(self, self.root.get("/Pages")) if self.root else None
        if isinstance(pages_node, dict):
            walk(self.root.get("/Pages"), {})
        if not out:
            for num in sorted(self.offsets):
                obj = self.resolve(Ref(num, 0))
                if isinstance(obj, dict) and _name(obj.get("/Type")) == "Page":
                    out.append(obj)
        return out

    def read_stream(self, value: Any) -> bytes:
        value = _resolve(self, value)
        if isinstance(value, Stream):
            return value.decoded()
        return b""


def _name(value: Any) -> str:
    return value.name if isinstance(value, Name) else (str(value) if value is not None else "")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------- #
# fonts
# --------------------------------------------------------------------------- #


GLYPH_NAMES = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$",
    "percent": "%", "ampersand": "&", "quotesingle": "'", "parenleft": "(",
    "parenright": ")", "asterisk": "*", "plus": "+", "comma": ",", "hyphen": "-",
    "period": ".", "slash": "/", "zero": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "colon": ":", "semicolon": ";", "less": "<", "equal": "=", "greater": ">",
    "question": "?", "at": "@", "bracketleft": "[", "backslash": "\\",
    "bracketright": "]", "asciicircum": "^", "underscore": "_", "grave": "`",
    "braceleft": "{", "bar": "|", "braceright": "}", "asciitilde": "~",
    "endash": "\u2013", "emdash": "\u2014", "quotedblleft": "\u201c",
    "quotedblright": "\u201d", "quoteleft": "\u2018", "quoteright": "\u2019",
    "bullet": "\u2022", "dagger": "\u2020", "daggerdbl": "\u2021",
    "section": "\u00a7", "paragraph": "\u00b6", "periodcentered": "\u00b7",
    "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl",
    "dotlessi": "\u0131", "germandbls": "\u00df", "ae": "\u00e6", "AE": "\u00c6",
    "oe": "\u0153", "OE": "\u0152", "oslash": "\u00f8", "Oslash": "\u00d8",
    "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4",
    "epsilon": "\u03b5", "zeta": "\u03b6", "eta": "\u03b7", "theta": "\u03b8",
    "iota": "\u03b9", "kappa": "\u03ba", "lambda": "\u03bb", "mu": "\u03bc",
    "nu": "\u03bd", "xi": "\u03be", "omicron": "\u03bf", "pi": "\u03c0",
    "rho": "\u03c1", "sigma": "\u03c3", "tau": "\u03c4", "upsilon": "\u03c5",
    "phi": "\u03c6", "chi": "\u03c7", "psi": "\u03c8", "omega": "\u03c9",
    "Gamma": "\u0393", "Delta": "\u0394", "Theta": "\u0398", "Lambda": "\u039b",
    "Xi": "\u039e", "Pi": "\u03a0", "Sigma": "\u03a3", "Phi": "\u03a6",
    "Psi": "\u03a8", "Omega": "\u03a9", "minus": "\u2212", "multiply": "\u00d7",
    "divide": "\u00f7", "plusminus": "\u00b1", "lessequal": "\u2264",
    "greaterequal": "\u2265", "notequal": "\u2260", "approxequal": "\u2248",
    "infinity": "\u221e", "summation": "\u2211", "product": "\u220f",
    "radical": "\u221a", "integral": "\u222b", "partialdiff": "\u2202",
    "nabla": "\u2207", "arrowright": "\u2192", "arrowleft": "\u2190",
}

STANDARD_ENCODING = {
    0x27: "\u2019", 0x60: "\u2018", 0xA0: " ", 0xAD: "-",
}


class Font:
    def __init__(self, pdf: PDFDocument, spec: Dict[str, Any]):
        self.pdf = pdf
        self.spec = spec
        self.subtype = _name(spec.get("/Subtype"))
        self.base_font = _name(spec.get("/BaseFont"))
        self.tounicode: Dict[int, str] = {}
        self.code_bytes = 1
        self.widths: Dict[int, float] = {}
        self.default_width = 500.0
        self.encoding: Dict[int, str] = {}
        self.composite = self.subtype == "Type0"
        self.has_tounicode = False
        self.missing = 0
        self._load_tounicode()
        self._load_widths()
        if not self.composite:
            self._load_encoding()

    def _load_tounicode(self) -> None:
        stream = self.pdf.resolve(self.spec.get("/ToUnicode")) if isinstance(self.spec.get("/ToUnicode"), Ref) else self.spec.get("/ToUnicode")
        if not isinstance(stream, Stream):
            return
        try:
            data = stream.decoded().decode("latin-1", "replace")
        except Exception:
            return
        self.has_tounicode = True
        codespace = re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", _block(data, "begincodespacerange", "endcodespacerange"))
        if codespace:
            self.code_bytes = max(1, len(codespace[0][0]) // 2)
        for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", _block(data, "beginbfchar", "endbfchar")):
            self.tounicode[int(src, 16)] = _utf16(dst)
        for lo, hi, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])",
                                      _block(data, "beginbfrange", "endbfrange")):
            start, end = int(lo, 16), int(hi, 16)
            if dst.startswith("["):
                items = re.findall(r"<([0-9A-Fa-f]+)>", dst)
                for i, item in enumerate(items):
                    if start + i <= end:
                        self.tounicode[start + i] = _utf16(item)
            else:
                base = _utf16(dst.strip("<>"))
                if not base:
                    continue
                for code in range(start, min(end, start + 65536) + 1):
                    if len(base) == 1:
                        self.tounicode[code] = chr((ord(base) + (code - start)) & 0xFFFF)
                    else:
                        self.tounicode[code] = base + chr(code - start)

    def _load_widths(self) -> None:
        widths = self.pdf.resolve(self.spec.get("/Widths")) if isinstance(self.spec.get("/Widths"), Ref) else self.spec.get("/Widths")
        first = self.spec.get("/FirstChar")
        if isinstance(widths, list) and isinstance(first, (int, float)):
            base = int(first)
            for i, w in enumerate(widths):
                try:
                    self.widths[base + i] = float(self.pdf.resolve(w) if isinstance(w, Ref) else w)
                except (TypeError, ValueError):
                    continue
        descendant = self.pdf.resolve(self.spec.get("/DescendantFonts")) if isinstance(self.spec.get("/DescendantFonts"), Ref) else self.spec.get("/DescendantFonts")
        if isinstance(descendant, list) and descendant:
            sub = self.pdf.resolve(descendant[0])
            if isinstance(sub, dict):
                dw = self.pdf.resolve(sub.get("/DW"))
                if isinstance(dw, (int, float)):
                    self.default_width = float(dw)
                w = self.pdf.resolve(sub.get("/W"))
                if isinstance(w, list):
                    self._load_cid_widths(w)

    def _load_cid_widths(self, w: List[Any]) -> None:
        i = 0
        while i < len(w):
            first = _int(_resolve(self.pdf, w[i]))
            if i + 1 < len(w) and isinstance(_resolve(self.pdf, w[i + 1]), list):
                arr = _resolve(self.pdf, w[i + 1])
                for j, width in enumerate(arr):
                    self.widths[first + j] = _float(_resolve(self.pdf, width), 500.0)
                i += 2
            elif i + 2 < len(w):
                last = _int(_resolve(self.pdf, w[i + 1]))
                width = _float(_resolve(self.pdf, w[i + 2]), 500.0)
                for code in range(first, min(last, first + 65536) + 1):
                    self.widths[code] = width
                i += 3
            else:
                break

    def _load_encoding(self) -> None:
        enc = self.spec.get("/Encoding")
        base = enc
        differences = None
        if isinstance(enc, dict):
            base = enc.get("/BaseEncoding")
            differences = self.pdf.resolve(enc.get("/Differences")) if isinstance(enc.get("/Differences"), Ref) else enc.get("/Differences")
        codec = "cp1252"
        if _name(base) == "MacRomanEncoding":
            codec = "mac_roman"
        for code in range(32, 256):
            try:
                self.encoding[code] = bytes([code]).decode(codec)
            except UnicodeDecodeError:
                self.encoding[code] = ""
        if isinstance(differences, list):
            code = 0
            for item in differences:
                item = self.pdf.resolve(item)
                if isinstance(item, (int, float)):
                    code = int(item)
                elif isinstance(item, Name):
                    self.encoding[code] = GLYPH_NAMES.get(item.name, _glyph_to_unicode(item.name))
                    code += 1

    def decode(self, data: bytes) -> List[Tuple[int, str, float]]:
        """Return (char_code, unicode_text, width_in_text_space) tuples."""
        out: List[Tuple[int, str, float]] = []
        if self.composite:
            for i in range(0, len(data) - 1, 2):
                code = (data[i] << 8) | data[i + 1]
                text = self.tounicode.get(code)
                if text is None:
                    text = "\ufffd"
                    self.missing += 1
                out.append((code, text, self.widths.get(code, self.default_width)))
            return out
        for byte in data:
            code = byte
            if self.tounicode:
                text = self.tounicode.get(code)
            else:
                text = self.encoding.get(code)
            if text is None:
                text = chr(code) if 32 <= code < 127 else "\ufffd"
                self.missing += 1
            out.append((code, text, self.widths.get(code, self.default_width)))
        return out


def _block(text: str, start: str, end: str) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i + len(start))
    return text[i + len(start): j if j >= 0 else len(text)]


def _utf16(hexstr: str) -> str:
    try:
        raw = bytes.fromhex(hexstr)
    except ValueError:
        return ""
    if len(raw) == 1:
        return chr(raw[0])
    try:
        return raw.decode("utf-16-be")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")


def _glyph_to_unicode(name: str) -> str:
    if name in GLYPH_NAMES:
        return GLYPH_NAMES[name]
    if name.startswith("uni") and len(name) >= 7:
        try:
            return chr(int(name[3:7], 16))
        except ValueError:
            pass
    base = name.split(".")[0]
    return GLYPH_NAMES.get(base, "")


# --------------------------------------------------------------------------- #
# content stream interpretation
# --------------------------------------------------------------------------- #


def _mul(m1: Tuple[float, ...], m2: Tuple[float, ...]) -> Tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2,
            c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


def _apply(m: Tuple[float, ...], x: float, y: float) -> Tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _scale(m: Tuple[float, ...]) -> float:
    return max(0.01, math.hypot(m[0], m[1]))


class _Clip:
    pass


def extract_page(pdf: PDFDocument, page: Dict[str, Any], number: int) -> Page:
    box = _resolve(pdf, page.get("/CropBox") or page.get("/MediaBox") or [0, 0, 612, 792])
    try:
        x0, y0, x1, y1 = [float(_resolve(pdf, v)) for v in box[:4]]
    except Exception:
        x0, y0, x1, y1 = 0.0, 0.0, 612.0, 792.0
    width, height = max(1.0, abs(x1 - x0)), max(1.0, abs(y1 - y0))
    rotation = _int(page.get("/Rotate", 0)) % 360
    out = Page(number=number, width=width, height=height, rotation=rotation)
    resources = _resolve(pdf, page.get("/Resources")) or {}
    contents = page.get("/Contents")
    streams = contents if isinstance(contents, list) else [contents]
    data = b"\n".join(pdf.read_stream(s) for s in streams)
    if not data:
        return out
    try:
        _interpret(pdf, data, resources, out, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), 0,
                   origin=(x0, y0), rotation=rotation)
    except Exception as exc:  # noqa: BLE001
        out.warnings.append("content stream stopped: %s: %s" % (type(exc).__name__, exc))
    if rotation not in (0, 180):
        out.warnings.append("page rotation %d not fully normalised" % rotation)
    return out


def _to_page(x: float, y: float, origin: Tuple[float, float], height: float) -> Tuple[float, float]:
    return (x - origin[0], height - (y - origin[1]))


def _interpret(pdf: PDFDocument, data: bytes, resources: Dict[str, Any], page: Page,
               ctm: Tuple[float, ...], depth: int, origin: Tuple[float, float], rotation: int) -> None:
    reader = Reader(data)
    operands: List[Any] = []
    stack: List[Tuple[Tuple[float, ...], Dict[str, Any]]] = []
    font_cache: Dict[str, Font] = {}
    state: Dict[str, Any] = {
        "ctm": ctm, "font": None, "size": 10.0, "Tc": 0.0, "Tw": 0.0, "Tz": 100.0,
        "TL": 0.0, "Ts": 0.0, "tm": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        "lm": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    }
    path_lines: List[Tuple[float, float, float, float]] = []
    path_rects: List[Tuple[float, float, float, float]] = []
    current_point = None
    start_point = None

    def font_for(name: str) -> Optional[Font]:
        if name in font_cache:
            return font_cache[name]
        fonts = _resolve(pdf, resources.get("/Font")) or {}
        spec = _resolve(pdf, fonts.get(name))
        if not isinstance(spec, dict):
            return None
        font = Font(pdf, spec)
        font_cache[name] = font
        return font

    def push_state() -> None:
        stack.append((state["ctm"], {k: v for k, v in state.items() if k != "ctm"}))

    def pop_state() -> None:
        if stack:
            ctm_, rest = stack.pop()
            state["ctm"] = ctm_
            state.update(rest)

    def show(text: bytes) -> None:
        font = state.get("font")
        if font is None:
            return
        size = float(state["size"])
        tm = state["tm"]
        ctm_ = state["ctm"]
        full = _mul(tm, ctm_)
        start_x, start_y = _apply(full, 0.0, 0.0)
        tx = 0.0
        chars = font.decode(text)
        for code, uni, w in chars:
            advance = w / 1000.0 * size + state["Tc"]
            if code == 32 or uni == " ":
                advance += state["Tw"]
            tx += advance
        tx *= state["Tz"] / 100.0
        end_x, end_y = _apply(full, tx, 0.0)
        page_x, page_y = _to_page(start_x, start_y, origin, page.height)
        size_dev = max(1.0, size * _scale(full))
        text = "".join(c[1] for c in chars)
        if text:
            end_page = _to_page(end_x, end_y, origin, page.height)
            x0 = min(page_x, end_page[0])
            x1 = max(page_x, end_page[0])
            if x1 - x0 < 0.5 * size_dev:
                x1 = x0 + 0.5 * size_dev * max(1, len(text))
            baseline = page_y
            run = Run(
                text=text,
                x0=x0, y0=baseline - size_dev * 0.82,
                x1=x1,
                y1=baseline + size_dev * 0.22,
                size=size_dev, font=font.base_font, baseline=baseline,
                seq=len(page.runs),
                flags=(1 if ("Bold" in font.base_font or "bold" in font.base_font) else 0),
                dir=(full[0] / _scale(full), full[1] / _scale(full)),
            )
            page.runs.append(run)
        # advance text matrix
        state["tm"] = _mul((1.0, 0.0, 0.0, 1.0, tx, 0.0), tm)

    while True:
        reader.skip()
        if reader.pos >= len(reader.data):
            break
        token = reader.token()
        if token is None:
            break
        if not isinstance(token, str) or isinstance(token, Name):
            operands.append(token)
            continue
        op = token
        try:
            if op == "q":
                push_state()
            elif op == "Q":
                pop_state()
            elif op == "cm" and len(operands) >= 6:
                m = tuple(float(v) for v in operands[-6:])
                state["ctm"] = _mul(m, state["ctm"])
            elif op == "BT":
                state["tm"] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                state["lm"] = state["tm"]
            elif op == "Tf" and len(operands) >= 2:
                state["font"] = font_for(str(operands[-2]))
                state["size"] = float(operands[-1])
            elif op == "Td" and len(operands) >= 2:
                tx, ty = float(operands[-2]), float(operands[-1])
                state["lm"] = _mul((1.0, 0.0, 0.0, 1.0, tx, ty), state["lm"])
                state["tm"] = state["lm"]
            elif op == "TD" and len(operands) >= 2:
                tx, ty = float(operands[-2]), float(operands[-1])
                state["TL"] = -ty
                state["lm"] = _mul((1.0, 0.0, 0.0, 1.0, tx, ty), state["lm"])
                state["tm"] = state["lm"]
            elif op == "Tm" and len(operands) >= 6:
                state["tm"] = tuple(float(v) for v in operands[-6:])
                state["lm"] = state["tm"]
            elif op == "T*":
                state["lm"] = _mul((1.0, 0.0, 0.0, 1.0, 0.0, -float(state["TL"])), state["lm"])
                state["tm"] = state["lm"]
            elif op == "Tc" and operands:
                state["Tc"] = float(operands[-1])
            elif op == "Tw" and operands:
                state["Tw"] = float(operands[-1])
            elif op == "Tz" and operands:
                state["Tz"] = float(operands[-1])
            elif op == "TL" and operands:
                state["TL"] = float(operands[-1])
            elif op == "Ts" and operands:
                state["Ts"] = float(operands[-1])
            elif op == "Tj" and operands and isinstance(operands[-1], bytes):
                show(operands[-1])
            elif op == "'" and operands and isinstance(operands[-1], bytes):
                state["lm"] = _mul((1.0, 0.0, 0.0, 1.0, 0.0, -float(state["TL"])), state["lm"])
                state["tm"] = state["lm"]
                show(operands[-1])
            elif op == '"' and len(operands) >= 3 and isinstance(operands[-1], bytes):
                state["Tw"] = float(operands[-3])
                state["Tc"] = float(operands[-2])
                state["lm"] = _mul((1.0, 0.0, 0.0, 1.0, 0.0, -float(state["TL"])), state["lm"])
                state["tm"] = state["lm"]
                show(operands[-1])
            elif op == "TJ" and operands and isinstance(operands[-1], list):
                for item in operands[-1]:
                    if isinstance(item, bytes):
                        show(item)
                    elif isinstance(item, (int, float)):
                        shift = -float(item) / 1000.0 * float(state["size"]) * state["Tz"] / 100.0
                        state["tm"] = _mul((1.0, 0.0, 0.0, 1.0, shift, 0.0), state["tm"])
            elif op == "re" and len(operands) >= 4:
                x, y, w, h = [float(v) for v in operands[-4:]]
                path_rects.append((x, y, w, h))
            elif op == "m" and len(operands) >= 2:
                current_point = (float(operands[-2]), float(operands[-1]))
                start_point = current_point
            elif op == "l" and len(operands) >= 2 and current_point is not None:
                nxt = (float(operands[-2]), float(operands[-1]))
                path_lines.append((current_point[0], current_point[1], nxt[0], nxt[1]))
                current_point = nxt
            elif op in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*"):
                _emit_path(path_lines, path_rects, state["ctm"], page, origin)
                path_lines = []
                path_rects = []
                current_point = start_point
            elif op == "Do" and operands:
                _do_xobject(pdf, str(operands[-1]), resources, page, state["ctm"], depth, origin, rotation)
            elif op == "BI":
                end = reader.data.find(b"EI", reader.pos)
                reader.pos = len(reader.data) if end < 0 else end + 2
            operands = []
        except Exception:
            operands = []
            continue


def _emit_path(lines: List[Tuple[float, float, float, float]], rects: List[Tuple[float, float, float, float]],
               ctm: Tuple[float, ...], page: Page, origin: Tuple[float, float]) -> None:
    for x1, y1, x2, y2 in lines:
        p1 = _apply(ctm, x1, y1)
        p2 = _apply(ctm, x2, y2)
        a = _to_page(p1[0], p1[1], origin, page.height)
        b = _to_page(p2[0], p2[1], origin, page.height)
        if abs(a[1] - b[1]) <= 1.2 and abs(a[0] - b[0]) >= 6:
            page.rules.append(Rule(min(a[0], b[0]), (a[1] + b[1]) / 2, max(a[0], b[0]),
                                   (a[1] + b[1]) / 2, 0.5))
        elif abs(a[0] - b[0]) <= 1.2 and abs(a[1] - b[1]) >= 6:
            page.rules.append(Rule((a[0] + b[0]) / 2, min(a[1], b[1]), (a[0] + b[0]) / 2,
                                   max(a[1], b[1]), 0.5))
    for x, y, w, h in rects:
        corners = [_apply(ctm, x, y), _apply(ctm, x + w, y), _apply(ctm, x, y + h), _apply(ctm, x + w, y + h)]
        pts = [_to_page(cx, cy, origin, page.height) for cx, cy in corners]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        if height <= 2.0 and width >= 6:
            page.rules.append(Rule(min(xs), (min(ys) + max(ys)) / 2, max(xs), (min(ys) + max(ys)) / 2, max(0.3, height)))
        elif width <= 2.0 and height >= 6:
            page.rules.append(Rule((min(xs) + max(xs)) / 2, min(ys), (min(xs) + max(xs)) / 2, max(ys), max(0.3, width)))


def _do_xobject(pdf: PDFDocument, name: str, resources: Dict[str, Any], page: Page,
                ctm: Tuple[float, ...], depth: int, origin: Tuple[float, float], rotation: int) -> None:
    if depth > 8:
        return
    xobjects = _resolve(pdf, resources.get("/XObject")) or {}
    spec = _resolve(pdf, xobjects.get(name))
    if not isinstance(spec, Stream):
        return
    subtype = _name(spec.dict.get("/Subtype"))
    if subtype == "Image":
        corners = [_apply(ctm, 0, 0), _apply(ctm, 1, 0), _apply(ctm, 0, 1), _apply(ctm, 1, 1)]
        pts = [_to_page(cx, cy, origin, page.height) for cx, cy in corners]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        page.images.append(Image(min(xs), min(ys), max(xs), max(ys), name))
        return
    if subtype != "Form":
        return
    matrix = spec.dict.get("/Matrix") or [1, 0, 0, 1, 0, 0]
    try:
        m = tuple(float(pdf.resolve(v)) for v in matrix)
    except Exception:
        m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    res = _resolve(pdf, spec.dict.get("/Resources")) or resources
    data = spec.decoded()
    _interpret(pdf, data, res, page, _mul(m, ctm), depth + 1, origin, rotation)


# --------------------------------------------------------------------------- #
# public entry point
# --------------------------------------------------------------------------- #


def parse_document(path: str, max_pages: Optional[int] = None) -> Document:
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(b"%PDF") and b"%PDF" not in data[:1024]:
        raise PDFError("not a PDF file (missing %PDF header)")
    doc = Document(backend="minipdf", backend_version=VERSION)
    pdf = PDFDocument(data)
    pages = pdf.pages()
    if not pages:
        raise PDFError("no page objects found")
    n = len(pages)
    if max_pages:
        n = min(n, max_pages)
    doc.n_pages = n
    info = pdf.trailer.get("/Info")
    if isinstance(info, dict):
        doc.metadata = {str(k).lstrip("/"): str(v) for k, v in info.items()
                        if isinstance(v, (str, bytes)) or isinstance(v, Name)}
    else:
        info_obj = _resolve(pdf, info)
        if isinstance(info_obj, dict):
            doc.metadata = {str(k).lstrip("/"): str(v) for k, v in info_obj.items()}
    doc.sha256 = ""
    doc.probe["warnings"] = pdf.warnings
    for idx, page_dict in enumerate(pages[:n]):
        try:
            doc.pages.append(extract_page(pdf, page_dict, idx + 1))
        except Exception as exc:  # noqa: BLE001
            page = Page(number=idx + 1, width=612, height=792)
            page.warnings.append("page extraction failed: %s: %s" % (type(exc).__name__, exc))
            doc.pages.append(page)
    return doc
