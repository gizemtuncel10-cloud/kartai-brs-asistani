"""Şematik analiz JSON'u (KARTAI çıktısı) ve datasheet klasörü. Kart verisini değiştirmez, yalnız okur."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .datasheets.loader import Datasheet, scan_datasheets as _scan
from .datasheets.matching import DatasheetMatcher


class BoardError(Exception):
    """Türkçe, kullanıcıya gösterilebilir hata."""


@dataclass
class Board:
    path: Path
    doc: dict

    @property
    def name(self) -> str:
        return str((self.doc.get("meta") or {}).get("board_name") or self.path.stem)

    @property
    def blocks(self) -> list[dict]:
        return [b for b in self.doc["blocks"] if isinstance(b, dict)]

    @property
    def components(self) -> list[dict]:
        return [c for c in self.doc["components"] if isinstance(c, dict)]

    @property
    def rails(self) -> list[dict]:
        return [r for r in self.doc.get("verified_rails") or [] if isinstance(r, dict)]

    @property
    def connectors(self) -> list[dict]:
        return sorted((c for c in self.components if c.get("category") == "connector" and c.get("populated", True)),
                      key=lambda c: natural(c.get("refdes")))

    @property
    def mpns(self) -> dict[str, list[str]]:
        """Datasheet'i aranacak parçalar (pasifler ve dizili olmayanlar hariç): MPN -> refdes'ler."""
        out: dict[str, list[str]] = {}
        for c in self.components:
            if c.get("mpn") and c.get("populated", True) and c.get("category") in ("ic", "discrete"):
                out.setdefault(str(c["mpn"]), []).append(str(c.get("refdes")))
        return out


def natural(text) -> list:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", str(text or "")) if p]


def _read_json(path: Path):
    data = path.read_bytes()
    try:
        return json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return json.loads(data.decode("cp1254", errors="replace"))


def load_board(path: str | Path) -> Board:
    path = Path(path)
    try:
        doc = _read_json(path)
    except OSError as exc:
        raise BoardError(f"Analiz dosyası açılamadı: {exc}") from exc
    except ValueError as exc:
        raise BoardError("Analiz dosyası geçerli bir JSON değil.") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("blocks"), list) or not isinstance(doc.get("components"), list):
        hint = " Bu bir netlist dosyasına benziyor; KARTAI'nin ürettiği '…_analiz.json' dosyasını seçin." \
            if isinstance(doc, dict) and "nets" in doc else ""
        raise BoardError("Bu dosya KARTAI şematik analiz çıktısı değil (blok ve parça listesi yok)." + hint)
    return Board(path, doc)


@dataclass
class DatasheetScan:
    files: int = 0
    matched: dict[str, Datasheet] = field(default_factory=dict)      # MPN -> datasheet
    missing: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)                  # ön ekten / dosya adından eşleşen, kontrol edin
    errors: list[str] = field(default_factory=list)


def scan_datasheets(folder: str | Path, board: Board | None) -> DatasheetScan:
    """KARTAI'nin okuyucusu ve parça numarası eşleştirme kurallarıyla (``datasheets/``)."""
    if not Path(folder).is_dir():
        raise BoardError(f"Klasör bulunamadı: {folder}")
    index = _scan(folder)
    out = DatasheetScan(files=len(index.datasheets),
                        errors=[f"{i.file}: {i.message}" for i in index.issues if i.kind in ("unreadable", "bad_format")])
    matcher = DatasheetMatcher(index.datasheets)
    for mpn in (board.mpns if board else {}):
        hit = matcher.match(mpn)
        if hit.datasheet is None:
            out.missing.append(mpn)
            continue
        out.matched[mpn] = hit.datasheet
        if hit.needs_review:
            out.review.append(f"{mpn} ({hit.datasheet.path.name})")
    return out
