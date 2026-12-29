"""HTML olarak dışa aktarılmış BRS'den maddeleri çıkarır. Tablo (sütun başlıklarıyla) ve düz metin düzeni tanınır; dosya
çalıştırılmaz, yalnız metni okunur."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from .text import fold, norm_token


class BrsFileError(Exception):
    """Türkçe, kullanıcıya gösterilebilir hata."""


@dataclass
class BrsItem:
    text: str
    id: str = ""
    section: str = ""
    fields: dict[str, str] = field(default_factory=dict)      # method, criteria (BRS'de varsa)


@dataclass
class BrsDocument:
    items: list[BrsItem] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    columns: set[str] = field(default_factory=set)            # belgede bulunan alanlar

    @property
    def lang(self) -> str:
        tr = sum(1 for i in self.items if not _SHALL.search(i.text) and _MUST_TR.search(i.text))
        return "tr" if tr > len(self.items) / 2 else "en"


_SHALL = re.compile(r"\bshall\b", re.I)
_MUST_TR = re.compile(r"m[ae]l[ıi](?:d[ıi]r|lar|ler)?\b", re.I)
_HEADING = re.compile(r"^(\d{1,2}(?:\.\d{1,3}){0,5})\.?\s+(\S.{1,120})$")
_ID = re.compile(r"^\[?((?=[^\s:\]]*\d)[A-Z][A-Za-z0-9]*(?:[_\-.][A-Za-z0-9]+)*[_\-]?\d+)\]?$")
_LEAD_ID = re.compile(r"^(?:\[([^\]\s]*\d[^\]\s]*)\]|((?=\S*\d)[A-Z][A-Za-z0-9]*(?:[_\-][A-Za-z0-9]+)*[_\-]\d+)\s*[:.\-–)])\s*(?=\S)")
_COLUMNS = {
    "id": {"reqid", "id", "requirementid", "maddeno", "identifier", "objectidentifier", "gereksinimno", "gereksinimid", "objectid"},
    "text": {"text", "requirement", "requirements", "requirementtext", "gereksinim", "gereksinimmetni", "metin", "description",
             "objecttext", "tanim", "madde", "maddemetni"},
    "type": {"exporttype", "type", "objecttype", "tur"},
    "method": {"vermethodlevel", "verificationmethod", "vermethod", "verificationlevel", "verificationmethodlevel", "dogrulamayontemi"},
    "criteria": {"acctestcriteria", "acceptancetestcriteria", "acceptancecriteria", "kabulkriteri", "kabultestiolcutu", "kabulolcutu"},
    "other": {"feature", "source", "safety", "hwswcommon", "rationale", "status", "priority", "risklvl", "risk", "keyparam", "notes", "links"},
}


def _clean(text: str) -> str:
    return " ".join(text.replace("\u00ad", "").split())


class _Reader(HTMLParser):
    """Belgeyi sırasıyla ("heading", metin) / ("p", metin) / ("row", tablo no, hücreler) olaylarına çevirir."""
    _BLOCK = {"p", "div", "li", "dt", "dd", "br", "tr", "table", "ul", "ol", "section", "article", "body", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple] = []
        self.text: list[str] = []
        self.skip = self.heading = 0
        self.tables: list[dict] = []
        self.count = 0

    def _flush(self) -> None:
        text = _clean("".join(self.text))
        self.text = []
        if text:
            self.events.append(("p", text))

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "title", "noscript"):
            self.skip += 1
        elif tag == "table":
            if not self._cell():
                self._flush()
            self.count += 1
            self.tables.append({"id": self.count, "row": None, "cell": None, "spans": {}})
        elif tag == "tr" and self.tables:
            self._end_row()
            self.tables[-1]["row"] = []
        elif tag in ("td", "th") and self.tables:
            t = self.tables[-1]
            self._end_cell()
            if t["row"] is None:
                t["row"] = []
            a = dict(attrs)

            def span(name):
                m = re.match(r"\d+", a.get(name) or "")
                return min(max(int(m.group()), 1), 1000) if m else 1
            t["cell"] = {"text": [], "col": span("colspan"), "row": span("rowspan")}
        elif re.fullmatch(r"h[1-6]", tag):
            if not self._cell():
                self._flush()
            self.heading, self._start = self.heading + 1, len(self._target())
        elif tag in self._BLOCK:
            if self._cell():
                self._target().append(" ")
            elif not self.heading:
                self._flush() if tag != "br" else self.text.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "title", "noscript"):
            self.skip = max(self.skip - 1, 0)
        elif tag in ("td", "th"):
            self._end_cell()
        elif tag == "tr":
            self._end_row()
        elif tag == "table" and self.tables:
            self._end_row()
            self.tables.pop()
        elif re.fullmatch(r"h[1-6]", tag) and self.heading:
            self.heading -= 1
            text = _clean("".join(self._target()[self._start:]))
            if text:
                self.events.append(("heading", text))
            if not self._cell():
                self.text = []
        elif tag in self._BLOCK and not self._cell() and not self.heading:
            self._flush()

    def _cell(self):
        return self.tables[-1]["cell"] if self.tables else None

    def _target(self) -> list[str]:
        cell = self._cell()
        return cell["text"] if cell else self.text

    def handle_data(self, data):
        if not self.skip:
            self._target().append(data)

    def _end_cell(self) -> None:
        t = self.tables[-1] if self.tables else None
        if not t or not t["cell"]:
            return
        cell, row = t["cell"], t["row"]
        self._carry(t)
        text = _clean("".join(cell["text"]))
        for i in range(cell["col"]):
            if cell["row"] > 1:
                t["spans"][len(row)] = [cell["row"] - 1, text if i == 0 else "", t.get("n", 0)]
            row.append(text if i == 0 else "")
        t["cell"] = None

    @staticmethod
    def _carry(t) -> None:
        """Üst satırdan süren (rowspan) hücreler."""
        while (s := t["spans"].get(len(t["row"]))) and s[2] < t.get("n", 0):
            at = len(t["row"])
            t["row"].append(s[1])
            s[0] -= 1
            s[2] = t.get("n", 0)
            if s[0] <= 0:
                del t["spans"][at]

    def _end_row(self) -> None:
        t = self.tables[-1] if self.tables else None
        if not t or t["row"] is None:
            return
        self._end_cell()
        self._carry(t)
        if any(t["row"]):
            self.events.append(("row", t["id"], t["row"]))
        t["row"], t["n"] = None, t.get("n", 0) + 1


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    m = re.search(rb"charset\s*=\s*[\"']?\s*([\w\-]+)", data[:4096], re.I)
    for name in ([m.group(1).decode("ascii", "ignore")] if m else []) + ["utf-8-sig", "cp1254"]:
        try:
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("cp1254", errors="replace")


def _header(row: list[str]) -> dict[str, int] | None:
    cols: dict[str, int] = {}
    known = 0
    for c, value in enumerate(row):
        key = norm_token(value)
        for name, words in _COLUMNS.items():
            if key in words:
                known += 1
                if name != "other":
                    cols.setdefault(name, c)
    return cols if known >= 2 and cols.keys() & {"id", "text"} else None


def _is_requirement(text: str) -> bool:
    return bool(_SHALL.search(text) or _MUST_TR.search(text))


def parse_brs(html: str) -> BrsDocument:
    reader = _Reader()
    reader.feed(html)
    reader.close()
    reader._flush()
    doc = BrsDocument()
    tables: dict[int, list[list[str]]] = {}
    for e in reader.events:
        if e[0] == "row":
            tables.setdefault(e[1], []).append(e[2])
    headers: dict[int, tuple[dict[str, int], list[str]]] = {}
    for tid, rows in tables.items():
        for row in rows[:6]:
            cols = _header(row)
            if cols is None:
                continue
            if "text" not in cols:                       # şablonda metin sütununun başlığı belgenin adı: en uzun metinli sütun
                free = [c for c in range(len(row)) if c not in cols.values() and norm_token(row[c]) not in _COLUMNS["other"]]
                size = {c: sum(len(r[c]) for r in rows if r is not row and c < len(r)) for c in free}
                if not size or not max(size.values()):
                    continue
                cols["text"] = max(size, key=size.get)
            headers[tid] = (cols, row)
            break
    section, pending, known = "", "", {}

    def add(text: str, rid: str, **fields) -> None:
        if not rid and (m := _LEAD_ID.match(text)):
            rid, text = m.group(1) or m.group(2), text[m.end():]
        item = BrsItem(text, rid, section, {k: v for k, v in fields.items() if v})
        doc.items.append(item)
        if rid:
            known.setdefault(rid, item)

    def enter(title: str) -> None:
        nonlocal section
        section = title
        if title not in doc.sections:
            doc.sections.append(title)

    for e in reader.events:
        if e[0] == "heading":
            if not _is_requirement(e[1]):
                enter(e[1])
                pending = ""
                continue
            e = ("p", e[1])
        if e[0] == "p":
            text = e[1]
            if _is_requirement(text):
                add(text, pending)
                pending = ""
            elif m := _ID.match(text):
                pending = m.group(1)
            elif _HEADING.match(text) and len(text) < 100 and not text.endswith((".", ":", ";")) and not re.search(r"\s\d{1,3}$", text):
                enter(text)                              # sonu sayfa numarasıyla biten satır içindekilerdir
            continue
        _kind, tid, row = e
        if tid not in headers:
            ids = [m.group(1) for c in row if (m := _ID.match(c))]
            texts = [c for c in row if _is_requirement(c)]
            if texts and (ids or len([c for c in row if c]) <= 3):
                add(max(texts, key=len), ids[0] if ids else "")
            continue
        cols, head = headers[tid]
        if row is head or row == head:
            continue
        cell = {name: row[c] if c < len(row) else "" for name, c in cols.items()}
        text, kind = cell.get("text", ""), fold(cell.get("type", ""))
        doc.columns |= cols.keys() & {"method", "criteria", "id"}
        if text in known:                                # doğrulama matrisi: maddenin yöntem ve ölçütü
            known[text].fields.update({k: cell[k] for k in ("method", "criteria") if cell.get(k)})
        elif cell.get("id") in known and not _is_requirement(text):
            known[cell["id"]].fields.update({k: cell[k] for k in ("method", "criteria") if cell.get(k)})
        elif _is_requirement(text) or "requirement" in kind and text:
            add(text, cell.get("id", ""), method=cell.get("method", ""), criteria=cell.get("criteria", ""))
        elif text and ("heading" in kind or "baslik" in kind or _HEADING.match(text) and len(text) < 120):
            enter(text)
    missing = sum(1 for i in doc.items if not i.id)
    if missing and doc.items:
        doc.warnings.append(f"{missing} maddenin numarası bulunamadı.")
    if not doc.sections:
        doc.warnings.append("Bölüm başlığı bulunamadı.")
    return doc


def read_brs(path: str | Path) -> BrsDocument:
    path = Path(path)
    if path.suffix.lower() not in (".htm", ".html"):
        raise BrsFileError("BRS dosyası .html ya da .htm olmalı.")
    try:
        doc = parse_brs(_decode(path.read_bytes()))
    except OSError as exc:
        raise BrsFileError(f"BRS dosyası açılamadı: {exc}") from exc
    if not doc.items:
        raise BrsFileError("Dosyada gereksinim bulunamadı ('shall' ya da '-malıdır' geçen madde yok).")
    return doc
