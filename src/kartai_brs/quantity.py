"""Metindeki birimli değerler: okuma, karşılaştırma ve yazma. Modelin yazdığı sayının dayanağı bununla denetlenir."""
from __future__ import annotations

import re

_SCALE = {"": 1.0, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
_NUM = r"\d+(?:[.,]\d+)?"
_UNIT = (r"(?:(?P<word>milliseconds?|MegaOhms?|megaohms?|°\s?C|℃|°|%|ppm|RPM|rpm)"
         r"|(?P<pre>[pnuµμmkKMG])?(?P<base>V(?:DC|AC|dc|ac|pp|p|rms|RMS)?|[Bb]ps|[Bb](?:it)?/sn?|T/s|Amper|[Aa]mps?|A|Hz|Watts?|W|[Oo]hms?|Ω|Ω|sec(?:onds?)?|sn|s|F|H))"
         r"(?![A-Za-zçğıöşüÇĞİÖŞÜ])")
_SPLIT_VOLT = re.compile(r"(?<![\d.,])(\d+)V(\d+)(?!\d)")                      # 3V3, 1V8
_QTY = re.compile(rf"(?<![\d.,])(?P<num>{_NUM})\s*(?:VDC\s*)?(?:{_UNIT})")
_RANGE = re.compile(rf"(?<![\d.,])(?P<first>{_NUM})\s*(?:-|–|−|~|\.\.\.?|…|/|to|ile|and|ve|±|\+/-)\s*[+\-−–±]?\s*(?={_NUM}\s*{_UNIT})")
_KIND = {"v": "V", "a": "A", "h": "Hz", "w": "W", "o": "Ω", "Ω": "Ω", "s": "s", "f": "F"}

Quantity = tuple[float, str]


def _kind(m: re.Match) -> tuple[float, str]:
    word = m.group("word")
    if word:
        low = word.lower()
        return (1e-3, "s") if low.startswith("milli") else (1e6, "Ω") if low.startswith("mega") else \
            (1.0, low) if low in ("%", "ppm", "rpm", "°") else (1.0, "°C")
    base = m.group("base")
    if base.lower().endswith("bps") or "/" in base:
        return _SCALE[m.group("pre") or ""], "T/s" if base[0] == "T" else "bit/s"
    kind = "H" if base == "H" else "Hz" if base == "Hz" else _KIND.get(base[0].lower(), _KIND.get(base[0], base))
    return _SCALE[m.group("pre") or ""], kind


def find_quantities(text: str) -> list[tuple[Quantity, str, int]]:
    """``((değer, birim), yazılışı, konumu)``. "7 - 25 V" aralığında ilk sayı da birim alır. İşaret atılır."""
    out = [((float(f"{m.group(1)}.{m.group(2)}"), "V"), m.group(0), m.start()) for m in _SPLIT_VOLT.finditer(text)]
    text = _SPLIT_VOLT.sub(lambda m: " " * len(m.group(0)), text)
    for m in _QTY.finditer(text):
        scale, kind = _kind(m)
        out.append(((float(m.group("num").replace(",", ".")) * scale, kind), m.group(0).strip(), m.start()))
    for m in _RANGE.finditer(text):
        unit = _QTY.search(text, m.end())
        if unit:
            scale, kind = _kind(unit)
            if kind == "%":                                    # "5 V ± 2 %": 5'in birimi % değildir
                continue
            out.append(((float(m.group("first").replace(",", ".")) * scale, kind), m.group("first"), m.start()))
    return sorted(out, key=lambda x: x[2])


def known(q: Quantity, pool: set[Quantity]) -> bool:
    return any(kind == q[1] and abs(value - q[0]) <= 1e-3 * max(abs(value), abs(q[0]), 1e-15) for value, kind in pool)


def pool_of(text: str) -> set[Quantity]:
    return {q for q, _raw, _at in find_quantities(text)}


def fmt(value, unit: str) -> str | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    for limit, scale, pre in ((1e6, 1e6, "M"), (1e3, 1e3, "k"), (1.0, 1.0, ""), (1e-3, 1e-3, "m"), (0.0, 1e-6, "µ")):
        if abs(value) >= limit:
            break
    if unit == "V" and abs(value) >= 0.1 or value == 0:
        scale, pre = 1.0, ""
    return f"{value / scale:.5g} {pre}{unit}"


def volts(value: float) -> str:
    """Hesaplanan gerilim: iki ondalık yeter."""
    return f"{round(value, 2):g} V"


_PACKAGES = {"0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512"}
_OHM = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s*(m(?=R|Ω|OHM|Ohm|ohm)|[kKMR])?(\d*)\s*(?:R|Ω|OHMS?|Ohms?|ohms?)?(?![\w.])")


def parse_ohm(text) -> float | None:
    """"10k", "4K99", "0R", "100 1%", "10mR", "RES,10K,1%". Birden çok farklı değer varsa None."""
    if text is None:
        return None
    s = re.sub(r"\d+(?:[.,]\d+)?\s*(?:%|V\b|W\b|ppm)|\d/\d+\s*W", " ", str(text))
    values = set()
    for part in re.split(r"[;()\s]+|,(?!\d)|(?<!\d),", s):
        m = _OHM.fullmatch(part)
        if part in _PACKAGES or not m or (m.group(3) and not m.group(2)):
            continue
        head, mult, tail = m.group(1).replace(",", "."), m.group(2) or "", m.group(3)
        if tail and "." in head:
            continue
        values.add(float(f"{head}.{tail}" if tail else head) * {"": 1, "R": 1, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6}[mult])
    return values.pop() if len(values) == 1 else None
