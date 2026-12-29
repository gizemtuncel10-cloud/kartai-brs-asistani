"""BRS başlık iskeleti. 1, 2 ve 4-10. bölümler sabittir; 3. bölümün başlıkları kartın bloklarından önerilir ve
yazmadan önce kullanıcı onaylar (kullanıcı kararı)."""
from __future__ import annotations

from dataclasses import dataclass, field

from .board import Board, natural

# Başlığın altını kim doldurur
SOURCES = {
    "code": "Kod (kart verisi)",
    "code+model": "Kod + model",
    "model": "Model",
    "sample": "Örnek BRS, kontrol edin",
    "manual": "Elle",
}


@dataclass
class Section:
    number: str
    title: str
    source: str = ""                 # SOURCES anahtarı; boş: yalnız üst başlık
    note: str = ""
    block_ids: list[str] = field(default_factory=list)
    include: bool = True

    @property
    def level(self) -> int:
        return self.number.count(".") + 1

    @property
    def functional(self) -> bool:
        """Kullanıcının düzenleyebildiği fonksiyonel blok başlığı (3.2 ve sonrası)."""
        return self.number.startswith("3.") and self.number != "3.1"


_BEFORE = [
    ("1", "INTRODUCTION", "", ""),
    ("1.1", "Purpose", "model", ""),
    ("1.2", "Scope", "model", ""),
    ("1.3", "Reference Documents", "", ""),
    ("1.3.1", "Military Specification and Standards", "sample", "Örnek BRS'deki liste işaretli gelir"),
    ("1.3.2", "Company Documents", "sample", "Örnek BRS'deki liste işaretli gelir"),
    ("1.3.3", "Industry Specifications and Standards", "sample", "Örnek BRS'deki liste işaretli gelir"),
    ("1.4", "Acronyms and Definitions", "model", "Belgede geçen kısaltmalar"),
    ("2", "INTERFACE REQUIREMENTS", "", ""),
    ("2.1", "Mechanical Interface Requirements", "code", "Konnektör listesi karttan; boyut, ağırlık ve görünümler TBD"),
    ("2.2", "Power Interface Requirements", "code+model",
     "Gerilim, akım ve tolerans dönüştürücü datasheet'lerinden; akım kapasiteden türetilir, onayınıza sunulur"),
    ("2.3", "Electrical Interface Requirements", "code", "Konnektör pinout tabloları"),
    ("3", "FUNCTIONAL REQUIREMENTS", "", ""),
    ("3.1", "Architecture", "code+model", "Mimari özeti ve blok şeması"),
]
_AFTER = [
    ("4", "ENVIRONMENTAL REQUIREMENTS", "sample", "Kartta karşılığı yok; parçaların ortak sıcaklık aralığı bilgi olarak eklenir"),
    ("5", "SAFETY REQUIREMENTS", "sample", "Kartta karşılığı yok"),
    ("6", "TESTABILITY REQUIREMENTS", "code+model", "Test noktaları ve erişim bilgisi"),
    ("7", "RELIABILITY REQUIREMENTS", "sample", "Kartta karşılığı yok"),
    ("8", "MAINTAINABILITY REQUIREMENTS", "sample", "Kartta karşılığı yok"),
    ("9", "TRACEABILITY MATRIX", "", ""),
    ("9.1", "Tracing Up", "manual", "Üst gereksinim dokümanı gerekir"),
    ("9.2", "Tracing Down", "manual", ""),
    ("10", "VERIFICATION AND ACCEPTANCE TEST CRITERIA MATRIX", "code", "Yazılan maddelerden çıkarılır"),
]
# Kendi başına kart işlevi olmayan blok türleri: listede işaretsiz gelir.
_MINOR_KINDS = {"passthrough", "indicator", "interface"}


def build_outline(board: Board | None) -> list[Section]:
    out = [Section(*row) for row in _BEFORE]
    if board is not None:
        for block in sorted(board.blocks, key=lambda b: natural(b.get("block_id"))):
            bid = str(block.get("block_id") or "")
            failed = block.get("status") == "failed"
            minor = block.get("kind") in _MINOR_KINDS
            note = "Bu blok analizde başarısız olmuş; içeriği eksik" if failed else str(block.get("function") or "")
            title = str(block.get("name") or bid)
            if any(s.title == title for s in out):               # maddeler başlığa adıyla bağlı: ad tekil olmalı
                title = f"{title} ({bid})"
            out.append(Section("3.0", title, "model", note, [bid], not minor))
    out += [Section(*row) for row in _AFTER]
    return renumber(out)


def renumber(sections: list[Section]) -> list[Section]:
    """Fonksiyonel başlıklar 3.2'den başlayarak sıralı numara alır; dışarıda bırakılanlar numara tüketmez."""
    n = 1
    for s in sections:
        if s.functional:
            n += 1 if s.include else 0
            s.number = f"3.{n}" if s.include else "3.-"
    return sections


def merge_sections(sections: list[Section], indexes: list[int]) -> list[Section]:
    """Seçili fonksiyonel başlıkları ilkinde birleştirir."""
    picked = [i for i in sorted(set(indexes)) if sections[i].functional]
    if len(picked) < 2:
        return sections
    first = sections[picked[0]]
    for i in picked[1:]:
        first.block_ids += [b for b in sections[i].block_ids if b not in first.block_ids]
        first.note = "; ".join(x for x in (first.note, sections[i].note) if x)
    first.include = True
    return renumber([s for i, s in enumerate(sections) if i not in picked[1:]])


def move_section(sections: list[Section], index: int, step: int) -> int:
    """Fonksiyonel başlığı yukarı/aşağı taşır; yeni sırasını döndürür."""
    target = index + step
    if not (0 <= target < len(sections)) or not (sections[index].functional and sections[target].functional):
        return index
    sections[index], sections[target] = sections[target], sections[index]
    renumber(sections)
    return target
