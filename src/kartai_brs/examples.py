"""İyi / kötü madde örnekleri (Excel: Arayüz, Bölüm, İyi Örnek, Kötü Örnek, Ek Bilgi, BRS Generation).

Sütunlar başlık adıyla tanınır (sıra, büyük/küçük harf ve Türkçe harf farkı önemsiz). Birleştirilmiş Bölüm hücresi
aşağı doğru sürer. "BRS Generation" o maddeyi yazarken uyulacak talimattır; örneği olmayan, yalnız talimat ya da ek
bilgi yazan satır da alınır. Birleştirilmiş hücrenin değeri kapsadığı bütün satırlarda geçerlidir. Örnekler uygulamaya gömülmez, yalnız kullanıcının dosyasından okunur.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


class ExampleSheetError(Exception):
    """Türkçe, kullanıcıya gösterilebilir hata."""


@dataclass
class Example:
    section: str
    good: str
    bad: str
    row: int
    info: str = ""                   # Ek bilgi
    guidance: str = ""               # BRS Generation: maddeyi yazarken dikkat edilecekler
    interface: str = ""              # Arayüz: Power, Ethernet…

    @property
    def topic(self) -> str:
        return " / ".join(dict.fromkeys(x for x in (self.interface, self.section) if x))


@dataclass
class ExampleSheet:
    examples: list[Example] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def sections(self) -> list[str]:
        return list(dict.fromkeys(e.section for e in self.examples if e.section))


def fold(text) -> str:
    """Karşılaştırma için: küçük harf, Türkçe harfsiz, tek boşluklu."""
    s = str(text if text is not None else "").replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)
    return " ".join(s.split())


def _field(header) -> str | None:
    words = set(fold(header).replace("/", " ").split())
    if words & {"iyi", "good"}:
        return "good"
    if words & {"kotu", "bad"}:
        return "bad"
    if words & {"generation", "talimat", "uretim", "uretimi"}:
        return "guidance"
    if "bilgi" in words or words & {"info", "information", "aciklama", "not", "notlar"}:
        return "info"
    if words & {"arayuz", "arabirim", "interface"}:
        return "interface"
    if words & {"bolum", "section", "baslik", "siniflandirma"}:
        return "section"
    return None


def load_sheets(path: str | Path) -> list[list[list]]:
    """Dosyadaki bütün sayfaların satırları."""
    path = Path(path)
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise ExampleSheetError("Örnek listesi .xlsx olmalı (eski .xls dosyasını Excel'de .xlsx olarak kaydedin).")
    try:
        from openpyxl import load_workbook
        book = load_workbook(path, data_only=True)
        sheets = [_rows(ws) for ws in book.worksheets]
        book.close()
    except Exception as exc:  # noqa: BLE001 - bozuk dosya, açık dosya, izin…
        raise ExampleSheetError(f"Dosya okunamadı: {exc}") from exc
    return sheets


def read_examples(path: str | Path) -> ExampleSheet:
    for rows in load_sheets(path):
        for i, row in enumerate(rows[:15]):
            cols: dict[str, int] = {}
            for c, value in enumerate(row):
                name = _field(value)
                if name:
                    cols.setdefault(name, c)
            if "good" in cols and len(cols) >= 2:
                return _collect(rows[i + 1:], cols, i + 2)
    raise ExampleSheetError("Başlık satırı bulunamadı. Sütunlar: Bölüm, İyi Örnek, Kötü Örnek.")


_EMPTY = {"-", "–", "—"}           # "örnek yok" anlamında yazılan çizgi


def clean_cell(value) -> str:
    text = str(value).strip() if value is not None else ""
    return "" if text in _EMPTY else text


def _rows(ws) -> list[list]:
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    for m in ws.merged_cells.ranges:                     # Excel değeri yalnız sol üst hücrede tutar
        value = ws.cell(m.min_row, m.min_col).value
        for r in range(m.min_row - 1, min(m.max_row, len(rows))):
            rows[r][m.min_col - 1] = value
    return rows


def _collect(rows, cols, first_row) -> ExampleSheet:
    out, section, interface = ExampleSheet(), "", ""
    inherited: list[int] = []
    same: list[int] = []
    if "bad" not in cols:
        out.warnings.append("'Kötü Örnek' sütunu yok; yalnız iyi örnekler kullanılacak.")
    if "section" not in cols:
        out.warnings.append("'Bölüm' sütunu yok; örnekler bütün bölümler için genel sayılacak.")
    for n, row in enumerate(rows, first_row):
        def cell(name):
            c = cols.get(name)
            return clean_cell(row[c] if c is not None and c < len(row) else None)
        own, own_interface = (" ".join(cell(x).split()) for x in ("section", "interface"))
        if own_interface and not own:
            section = own = own_interface                # arayüzü yazılı, bölümü boş: üstteki bölüm sürmesin
        interface = own_interface or ("" if own and own != section else interface)
        section = own or section
        good, bad = cell("good"), cell("bad")
        info, guidance = cell("info"), cell("guidance")
        if not (good or bad or info or guidance):
            continue
        if not section and "section" in cols:
            out.warnings.append(f"{n}. satır: Bölüm boş, genel örnek sayıldı.")
        elif not own and "section" in cols:
            inherited.append(n)
        if good and " ".join(good.split()).casefold() == " ".join(bad.split()).casefold():
            same.append(n)
        out.examples.append(Example(section, good, bad, n, info, guidance, interface))
    if not out.examples:
        raise ExampleSheetError("Başlık bulundu ama altında örnek yok.")
    if inherited:
        out.warnings.append("Bölümü boş satırlar üstteki bölüme sayıldı: " + ", ".join(map(str, inherited)) + ".")
    if same:
        out.warnings.append("İyi ve kötü örneği aynı olan satırlar: " + ", ".join(map(str, same)) + ".")
    return out
