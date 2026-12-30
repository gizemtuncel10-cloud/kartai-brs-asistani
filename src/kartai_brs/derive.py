"""Karttan ve datasheet'ten hesaplanan kart seviyesi değerler: giriş çalışma aralığı, akım sınırı, güç üst sınırı, ortak sıcaklık
aralığı. TBD yerine yazılabilecek, dayanağı belli değerlerdir; hepsi kullanıcının onayına sunulur."""
from __future__ import annotations

import re

from .facts import BoardFacts
from .limits import Limits
from .quantity import find_quantities, fmt, volts
from .text import fold

_OPERATING = re.compile(r"calisma|operating|giris gerilimi|input voltage|besleme|supply|aralig|aralik|range")
_NOT_OPERATING = re.compile(r"absolute|mutlak|maksimum deger|ters|reverse|dayan|withstand")
_TEMP = re.compile(r"sicakli|temperature|\btemp\b|\bta\b")
_NOT_TEMP = re.compile(r"junction|jonksiyon|eklem|depolama|storage|lehim|solder|shutdown|kapanma|kapatma|katsay|coefficient|olcum|measure|algila"
                       r"|sensor|dogrulu|accuracy|\btj\b|hyster|hister|esik|threshold|lead|bacak")
_TEMP_RANGE = re.compile(r"([-−–+]?\s?\d{1,3})\s*°?\s*C?\s*(?:to|ile|ila|-|–|…|\.\.\.?|/|~|,)\s*([-−–+]?\s?\d{1,3})\s*°?\s*C", re.I)


class Derived:
    def __init__(self, facts: BoardFacts, limits: Limits) -> None:
        self.f, self.limits = facts, limits

    # --- giriş rayları -------------------------------------------------------
    def _chain(self, net: str, rails: dict[str, dict]) -> set[str]:
        """Girişten korumaya, dönüştürülmeden aynı gerilimde süren raylar."""
        seen, todo = set(), [net]
        while todo:
            for n in self.limits._joined(todo.pop()):
                if n in seen:
                    continue
                seen.add(n)
                # Güç ağacı yedekli girişlerden yalnız birini yazabilir: rayı üreten (ORing, koruma) parçaya ya da aradaki
                # MOSFET/diyoda bağlı olmak da yeter.
                here = {ref for ref, _p in self.f.net_pins.get(n, []) if self.f.parts[ref].get("category") in ("ic", "discrete")}
                for r in rails.values():
                    if r["net"] in seen or r["voltage"] != rails[net]["voltage"] or r["voltage"] == "TBD" or r["net"] in self.limits.direct \
                            and r["role"] == "board_input":
                        continue                                 # öbür giriş bu girişin devamı değildir
                    made = {p["part"] for p in r["produced_by"]}
                    through = {ref for ref, _p in self.f.net_pins.get(r["net"], []) if self.f.parts[ref].get("category") == "discrete"}
                    if any(p["from_rail"] == n for p in r["produced_by"]) or here & (made | through):
                        todo.append(r["net"])
        return seen

    def inputs(self) -> dict[str, list[str]]:
        rails = {r["net"]: r for r in self.f.rail_facts()}
        out = {}
        for net, r in rails.items():
            if r["role"] != "board_input" or net not in self.limits.direct:
                continue
            chain, nominal = self._chain(net, rails), next((q[0] for q, _r, _a in find_quantities(r["voltage"])), None)
            low, high, lines = [], [], []
            for ref in self._parts_on(chain):
                for key, value in self.f.specs(ref).items():
                    k = fold(key)
                    v = [q[0] for q, _r, _a in find_quantities(value) if q[1] == "V"]
                    if len(v) >= 2 and _OPERATING.search(k) and not _NOT_OPERATING.search(k) and self.limits.about_net(ref, k, chain):
                        low.append((min(v), ref))
                        high.append((max(v), ref))
            for ref in self.f.parts:
                for t in self.f.thresholds(ref):
                    if t["rail"] in chain and t["kind"] == "uv":
                        low.append((t["high"], f"{ref} UV eşiği"))
                    elif t["rail"] in chain and t["kind"] == "ov":
                        high.append((t["low"], f"{ref} OV eşiği"))
            if low and high and nominal:
                (a, why_a), (b, why_b) = max(low), min(high)
                if a < nominal < b:
                    lines.append(f"çalışma aralığı {volts(a)} - {volts(b)} (hesaplanan; alt sınır {why_a}, üst sınır {why_b})")
            currents = [(x["typ"], f"{x['resistor']} ve {x['ic']} aşırı akım eşiği") for x in self.f.current_limits() if set(x["nets"]) & chain]
            currents += [(a, f"{ref} sigortası") for ref, a in self._fuses(chain)]
            if currents:
                amp, why = min(currents)
                lines.append(f"giriş akımı üst sınırı {fmt(amp, 'A')} (hesaplanan; {why})")
                if nominal:
                    lines.append(f"giriş gücü üst sınırı {fmt(round(amp * nominal, 1), 'W')} (hesaplanan; akım sınırı × nominal gerilim)")
            if lines:
                out[net] = lines
        return out

    def _parts_on(self, chain: set[str]) -> list[str]:
        return sorted({ref for n in chain for ref, _p in self.f.net_pins.get(n, [])
                       if self.f.parts[ref].get("category") == "ic"})

    def _fuses(self, chain: set[str]) -> list[tuple[str, float]]:
        out = []
        for ref in sorted({r for n in chain for r, _o in self.f._two_pin.get(n, [])}):
            c = self.f.parts[ref]
            if re.search(r"fuse|sigorta", fold(str(c.get("type") or ""))) or re.match(r"F\d", ref):
                text = f"{c.get('value') or ''} {c.get('description') or ''} {' '.join(v for k, v in self.f.specs(ref).items() if 'akim' in fold(k) or 'current' in fold(k))}"
                amps = [q[0] for q, _r, _a in find_quantities(text) if q[1] == "A"]
                if amps:
                    out.append((ref, amps[0]))
        return out

    # --- sıcaklık --------------------------------------------------------------
    def temperature(self) -> tuple[int, int, list[str]] | None:
        """(en yüksek alt sınır, en düşük üst sınır, verisi olmayan entegreler). Entegrelerin en az yarısında veri olmalı."""
        low, high, missing = [], [], []
        ics = [r for r, c in self.f.parts.items() if c.get("category") == "ic" and c.get("populated", True)]
        for ref in ics:
            ranges = []
            for key, value in self.f.sheet(ref).items():
                k = fold(key)
                if _TEMP.search(k) and not _NOT_TEMP.search(k) and not _NOT_TEMP.search(fold(value)):
                    ranges += [(int(re.sub(r"\s", "", a).replace("−", "-").replace("–", "-")), int(re.sub(r"\s", "", b).replace("−", "-").replace("–", "-")))
                               for a, b in _TEMP_RANGE.findall(value)]
            ranges = [(a, b) for a, b in ranges if a < b and a <= 25 <= b]
            if ranges:
                low.append(max(a for a, _b in ranges))
                high.append(min(b for _a, b in ranges))
            else:
                missing.append(ref)
        if not low or len(missing) > len(ics) / 2:
            return None
        return max(low), min(high), missing
