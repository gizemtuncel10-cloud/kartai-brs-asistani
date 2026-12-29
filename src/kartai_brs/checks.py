"""Gözden geçirme kuralları (Excel: Sınıflandırma, Kötü Örnek, İyi Örnek, BRS Check Requirement, BRS Check Design,
BRS Generation, Doğrulama Yöntemi, Doğrulama ölçütü). Sütunlar başlık adıyla tanınır; kurallar koda gömülmez."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .examples import Example, ExampleSheetError, clean_cell, fold, load_sheets


@dataclass
class CheckRule(Example):
    check: str = ""                  # BRS Check Requirement: maddenin yazımında aranacaklar
    design: str = ""                 # BRS Check Design: şematik ve datasheet ile karşılaştırma
    method: str = ""                 # Doğrulama Yöntemi
    criteria: str = ""               # doğrulama / kabul ölçütü


@dataclass
class CheckSheet:
    rules: list[CheckRule] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _column(header) -> str | None:
    text = fold(header).replace("/", " ")
    words = set(text.split())
    if words & {"check", "kontrol"}:
        return "design" if words & {"design", "tasarim"} else "check" if words & {"requirement", "gereksinim", "req", "req."} else None
    if words & {"iyi", "good"}:
        return "good"
    if words & {"kotu", "bad"}:
        return "bad"
    if words & {"generation", "talimat"}:
        return "guidance"
    if words & {"dogrulama", "verification", "kabul", "acceptance"} or text.startswith("ver"):
        return "method" if words & {"yontemi", "yontem", "method", "level", "seviyesi"} else "criteria"
    if words & {"bilgi", "info"}:
        return "info"
    if words & {"arayuz", "arabirim", "interface"}:
        return "interface"
    if words & {"siniflandirma", "sinif", "classification", "category", "kategori", "bolum", "section"}:
        return "section"
    return None


def read_checks(path: str | Path) -> CheckSheet:
    for rows in load_sheets(path):
        for i, row in enumerate(rows[:15]):
            cols: dict[str, int] = {}
            for c, value in enumerate(row):
                name = _column(value) if value is not None else None
                if name:
                    cols.setdefault(name, c)
            if len(cols) >= 2 and cols.keys() & {"check", "design", "good"}:
                return _collect(rows[i + 1:], cols, i + 2)
    raise ExampleSheetError("Başlık satırı bulunamadı. Sütunlar: Sınıflandırma, Kötü Örnek, İyi Örnek, BRS Check Requirement, BRS Check Design.")


def _collect(rows, cols: dict[str, int], first: int) -> CheckSheet:
    out, section = CheckSheet(), ""
    if "check" not in cols:
        out.warnings.append("'BRS Check Requirement' sütunu yok; maddeler yalnız iyi / kötü örneklere göre kontrol edilir.")
    if "section" not in cols:
        out.warnings.append("'Sınıflandırma' sütunu yok.")
    for n, row in enumerate(rows, first):
        v = {name: clean_cell(row[c] if c < len(row) else None) for name, c in cols.items()}
        interface, own = " ".join(v.pop("interface", "").split()), " ".join(v.pop("section", "").split())
        if not any(v.values()):
            continue
        section = own or interface or section
        out.rules.append(CheckRule(section, v.pop("good", ""), v.pop("bad", ""), n, interface=interface, **v))
    if not out.rules:
        raise ExampleSheetError("Başlık bulundu ama altında kural yok.")
    return out
