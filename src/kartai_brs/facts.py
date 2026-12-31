"""Karttan kodla çıkarılan kesin bilgiler: dış konnektöre ulaşan hatlar, rayların kaynağı, gerilim bölücüler ve akım
algılama dirençleri. Modele hazır verilir; model bağlantı aramaz, hesap yapmaz."""
from __future__ import annotations

import re
from collections import defaultdict

from .board import Board, natural
from .datasheets.loader import Datasheet
from .quantity import find_quantities, fmt, parse_ohm, volts
from .text import fold

SERIES_MAX_OHM = 1_000               # konnektörle arasında bu kadar seri direnç olan hat dışarıdan erişilir sayılır
_SHORT_PREFIX = re.compile(r"^(FB|IND|L|F)\d")
_SHORT_TYPE = ("ferrit", "inductor", "bobin", "bead", "fuse", "sigorta")
_THRESHOLD = ("esik", "threshold", "referans", "reference")
# Pin adı ile datasheet'teki yazımı farklı olabilir: UV pini, "Undervoltage comparator threshold", "VUV(th)"
_PIN_WORDS = (("uv", r"uv|under[- ]?volt|dusuk gerilim"), ("ov", r"(?<![a-z])v?ov(?!er)|ovlo|over[- ]?volt|asiri gerilim"),
              ("en", r"\b(en|enable|etkinlestirme|run|shdn|shutdown)\b"), ("run", r"\b(run|en|enable)\b"), ("shdn", r"shdn|shutdown|kapatma"),
              ("fb", r"\b(v?fb|v?ref|feedback|geri besleme|reference|referans)\b"), ("adj", r"\b(adj|ref|reference|referans)\b"))
_NOT_THRESHOLD = re.compile(r"hister|hyster|delay|gecikme|sure|akim|current|mutlak|absolute|clamp|cikis|output|sicakli|dogrulu|accuracy|aralig|aralik|range|giris gerilimi|input voltage")
_NAME_VOLT = re.compile(r"(?:^|[+_/])(?:(\d+)V(\d+)|(\d+(?:P\d+)?)V)(?![0-9A-Z]*OLT)", re.I)
_SUPPLY_PIN = re.compile(r"^(VCC|VIN|VDD|VS|V\+|IN|SOURCE|SRC|OUT|VOUT|SENSE|SNS)", re.I)
_SENSE = ("sense", "algilama", "current limit", "akim sinir", "overcurrent", "asiri akim", "limit threshold")


def flat(value, prefix: str = "") -> dict[str, str]:
    """İç içe datasheet alanlarını "üst > alt": metin olarak açar."""
    out: dict[str, str] = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(flat(v, f"{prefix} > {k}" if prefix else str(k)))
    elif isinstance(value, list):
        if all(not isinstance(v, (dict, list)) for v in value):
            out[prefix] = "; ".join(str(v) for v in value)
        else:
            for i, v in enumerate(value, 1):
                out.update(flat(v, f"{prefix} {i}"))
    elif value not in (None, ""):
        out[prefix] = str(value)
    return {k: v for k, v in out.items() if v and not re.match(
        r"(datasheet.?te (bulunmuyor|belirtilmemi)|uygulanmaz|gecerli degil|n/?a$)", fold(v))}


def _pin_pattern(name: str) -> re.Pattern | None:
    base = re.sub(r"[^a-z]", "", fold(name))
    for key, words in _PIN_WORDS:
        if base.startswith(key) or key in ("uv", "ov") and base.endswith(key):
            return re.compile(words)
    return None


def voltage_from_name(net: str) -> float | None:
    """"3V3" -> 3.3, "28VDC_2" -> 28, "5VDC_PRI" -> 5. Yalnız analizde nominal gerilim yoksa kullanılır."""
    m = _NAME_VOLT.search(net)
    if not m:
        return None
    return float(f"{m.group(1)}.{m.group(2)}") if m.group(1) else float(m.group(3).upper().replace("P", "."))


class BoardFacts:
    def __init__(self, board: Board, datasheets: dict[str, Datasheet] | None = None) -> None:
        self.board = board
        self.datasheets = datasheets or {}
        self.parts = {str(c.get("refdes")): c for c in board.components}
        self.rails = {str(r.get("net")): r for r in board.rails}
        self.grounds = {n for n, r in self.rails.items() if r.get("type") == "ground"}
        self.net_pins: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for ref, c in self.parts.items():
            if c.get("populated", True):
                for p in c.get("pins") or []:
                    if p.get("net"):
                        self.net_pins[str(p["net"])].append((ref, str(p.get("pin"))))
        self.nets = {str(p["net"]) for c in self.parts.values() for p in c.get("pins") or [] if p.get("net")}
        self._two_pin: dict[str, list[tuple[str, str]]] = defaultdict(list)     # net -> (parça, öbür net)
        for ref, c in self.parts.items():
            nets = [str(p["net"]) for p in c.get("pins") or [] if p.get("net")]
            if c.get("populated", True) and len(c.get("pins") or []) == 2 and len(set(nets)) == 2:
                self._two_pin[nets[0]].append((ref, nets[1]))
                self._two_pin[nets[1]].append((ref, nets[0]))
        self.reference_connectors = {str(c["refdes"]) for c in board.connectors if self._is_reference(c)}
        self._threshold_cache: dict[str, list[dict]] = {}
        self.external = self._external()
        self.dividers = self._dividers()
        self.senses = self._senses()

    @staticmethod
    def _is_reference(c: dict) -> bool:
        """JTAG/debug konnektörü ya da LED'li RJ45: üzerindeki besleme pini yük beslemek için değildir."""
        text = fold(f"{c.get('type') or ''} {c.get('description') or ''} {c.get('mpn') or ''}")
        nets = [str(p.get("net") or "") for p in c.get("pins") or []]
        return bool(re.search(r"jtag|debug|\bswd\b|program|rj-?45|magjack", text)) \
            or len(nets) <= 14 and any(re.search(r"JTAG|SWDIO|SWCLK|(^|_)TCK(_|$)", n, re.I) for n in nets)

    # --- parçalar ----------------------------------------------------------
    def ohm(self, ref: str) -> float | None:
        c = self.parts[ref]
        if not re.match(r"^R\d", ref) and "resist" not in fold(str(c.get("type") or "")) \
                and "direnc" not in fold(str(c.get("type") or "")):
            return None
        value = parse_ohm(c.get("value"))
        return value if value is not None else parse_ohm(c.get("description"))

    def is_short(self, ref: str) -> bool:
        kind = fold(str(self.parts[ref].get("type") or ""))
        return bool(_SHORT_PREFIX.match(ref)) and "transform" not in kind or any(w in kind for w in _SHORT_TYPE) \
            or self.ohm(ref) == 0

    def specs(self, ref: str) -> dict[str, str]:
        c = self.parts.get(ref) or {}
        ds = self.datasheets.get(str(c.get("mpn")))
        return {**flat(c.get("datasheet_specs") or {}), **flat(ds.specs if ds else {})}

    def _sheet_pin(self, ref: str, pin: dict):
        ds = self.datasheets.get(str((self.parts.get(ref) or {}).get("mpn")))
        return next((x for x in ds.pins if x.number == str(pin.get("pin"))), None) if ds else None

    def pin_name(self, ref: str, pin: dict) -> str:
        """Pinin datasheet adı; analizde yoksa datasheet dosyasından."""
        x = None if pin.get("datasheet_name") else self._sheet_pin(ref, pin)
        return str(pin.get("datasheet_name") or (x.name if x else "") or "")

    def _pin_texts(self, ref: str, pin: dict) -> list[str]:
        x = self._sheet_pin(ref, pin)
        texts = [pin.get("datasheet_electrical"), pin.get("datasheet_details")] + ([x.electrical, x.details] if x else [])
        return list(dict.fromkeys(str(t) for t in texts if t))

    def sheet(self, ref: str) -> dict[str, str]:
        """Parçanın datasheet'indeki bütün bilgi: teknik özellikler, pinler, notlar ve genel bilgiler."""
        c = self.parts.get(ref) or {}
        ds = self.datasheets.get(str(c.get("mpn")))
        out = self.specs(ref)
        for p in c.get("pins") or []:
            name, texts = self.pin_name(ref, p), self._pin_texts(ref, p)
            if texts:
                out.setdefault(f"Pin {p.get('pin')} {name}".strip(), "; ".join(texts))
        if ds:
            out.update({f"Genel > {k}": v for k, v in flat(ds.basic).items()})
            out.update({k if k not in out else f"Not > {k}": v for k, v in flat(ds.notes).items()})
        return out
    # --- dış konnektöre ulaşan hatlar --------------------------------------
    def _external(self) -> dict[str, list[str]]:
        """Net -> ulaşılan konnektör pinleri. Ferrit/bobin/sigorta/0 Ω ve küçük seri dirençlerden geçilir."""
        out: dict[str, list[str]] = defaultdict(list)
        for c in self.board.connectors:
            for p in c.get("pins") or []:
                net = p.get("net")
                if not net or net in self.grounds:
                    continue
                pin, seen, todo = f"{c['refdes']}.{p.get('pin')}", {str(net)}, [(str(net), [])]
                while todo:
                    at, via = todo.pop()
                    out[at].append(pin + (f" ({', '.join(via)} üzerinden)" if via else ""))
                    for ref, other in self._two_pin.get(at, []):
                        if other in seen or other in self.grounds or len(via) >= 3:
                            continue
                        r = self.ohm(ref)
                        series = r is not None and 0 < r <= SERIES_MAX_OHM and other not in self.rails and at not in self.rails
                        if self.is_short(ref) or series:
                            seen.add(other)
                            todo.append((other, [*via, ref]))
        return dict(out)

    def resistors(self, net: str) -> list[str]:
        """Hatta bağlı dirençler: pull-up/pull-down, sonlandırma, seri."""
        out = []
        for ref, other in self._two_pin.get(net, []):
            value = self.ohm(ref)
            if value:
                kind = "pull-down" if other in self.grounds else "pull-up" if other in self.rails else "seri ya da sonlandırma"
                tol = self.tolerance(ref)
                out.append(f"{ref} {fmt(value, 'Ω')}{f' ± {tol:g} %' if tol else ''} {kind}, {other}")
        return out

    def ground_facts(self) -> dict[str, dict]:
        """Toprak hatları: konnektör pinleri ve başka toprağa bağlayan parçalar (şasi - sinyal toprağı)."""
        out = {}
        for net in sorted(self.grounds & self.nets, key=natural):
            pins = [f"{r}.{p}" for r, p in self.net_pins[net] if self.parts[r].get("category") == "connector"]
            links = [" ".join(str(x) for x in (r, self.parts[r].get("value"), "->", o) if x)
                     for r, o in self._two_pin.get(net, []) if o in self.grounds and o != net and self.parts[r].get("populated", True)]
            out[net] = {"connector_pins": pins[:12], "connector_pin_count": len(pins), "pin_count": len(self.net_pins[net]),
                        **({"links_to_other_grounds": links[:12]} if links else {})}
        return out

    def timing_parts(self, nets) -> list[str]:
        """Bu hatlardaki kristal ve rezonatörler (frekans, ppm)."""
        out = {}
        for ref in {r for n in nets for r, _p in self.net_pins.get(n, [])}:
            c = self.parts[ref]
            if re.search(r"crystal|kristal|resonator|rezonator|oscillator|osilator|xtal", fold(f"{c.get('type') or ''} {c.get('description') or ''}")):
                out[ref] = f"{ref}: " + ", ".join(str(c[k]) for k in ("type", "value", "description", "mpn") if c.get(k))
        return [out[r] for r in sorted(out, key=natural)]

    # --- hesaplar ----------------------------------------------------------
    def _is_source(self, net: str) -> bool:
        """Ray listesinde olmayan ama besleme taşıyan net: MOSFET/diyot ya da entegrenin besleme pini bağlı."""
        return any(self.parts[r].get("category") == "discrete" or self.parts[r].get("category") == "ic" and any(
            str(p.get("pin")) == pin and _SUPPLY_PIN.match(str(p.get("datasheet_name") or "")) for p in self.parts[r].get("pins") or [])
            for r, pin in self.net_pins.get(net, []))

    def _dividers(self) -> dict[str, dict]:
        """Entegre pinine bağlı, tek kaynaktan toprağa giden direnç bölücüler: kaynak gerilimi / pin gerilimi çarpanı."""
        return {**self._divider_pass(self._is_source), **self._divider_pass(lambda _n: False)}      # raya ulaşan öncelikli

    def _divider_pass(self, is_source) -> dict[str, dict]:
        out = {}
        for net, members in self.net_pins.items():
            pins = [(r, p) for r, p in members if self.parts[r].get("category") == "ic"]
            if net in self.rails or not pins:
                continue
            nodes, edges, tops, todo = {net}, [], set(), [net]
            used: set[str] = set()
            while todo and len(nodes) <= 6:
                at = todo.pop()
                for ref, other in self._two_pin.get(at, []):
                    r = self.ohm(ref)
                    if not r or ref in used:
                        continue
                    used.add(ref)
                    edges.append((at, other, r, ref))
                    if other in self.rails or other != net and is_source(other):
                        tops |= {other} - self.grounds
                    elif other not in nodes:
                        nodes.add(other)
                        todo.append(other)
            grounded = any(o in self.grounds for _a, o, _r, _x in edges)
            if len(tops) != 1 or not grounded or len(nodes) > 6:
                continue
            ratio = _solve(sorted(nodes), edges, tops, self.grounds, net)
            if ratio and 0 < ratio < 0.999:
                top = tops.pop()
                for ref, pin in pins:
                    out[f"{ref}.{pin}"] = {"rail": top, "factor": 1 / ratio,
                                           "resistors": sorted((x for *_e, x in edges), key=natural)}
        return out

    def _senses(self) -> list[dict]:
        out = []
        for ref, c in self.parts.items():
            r = self.ohm(ref) if c.get("populated", True) else None
            nets = [str(p["net"]) for p in c.get("pins") or [] if p.get("net")]
            if r is None or not 0 < r < 1 or len(nets) != 2:
                continue
            both = {a for a, _p in self.net_pins[nets[0]]} & {a for a, _p in self.net_pins[nets[1]]}
            for ic in sorted(x for x in both if self.parts[x].get("category") == "ic"):
                out.append({"ic": ic, "resistor": ref, "ohm": r, "nets": nets})
        return out

    def _ranges(self, items: list[tuple[str, str]], low: float, high: float) -> list[tuple[float, float, float]]:
        """Datasheet satırlarından (en düşük, tipik, en yüksek). "> min / > typ / > max" satırları birleşir; "± %" uygulanır."""
        groups: dict[str, list[str]] = defaultdict(list)
        for k, t in items:
            stem = re.sub(r"\b(min|typ|tip|max|maks|nom)[a-z]*\b", "", fold(k)).strip(" >")
            parts = [t]
            if re.search(r"rising|yuksel", fold(t)) and re.search(r"falling|dus", fold(t)):
                parts = re.split(r"[;,/]\s+", t)                 # yükselen ve düşen eşik ayrı değerlerdir
            for n, part in enumerate(parts):
                groups[f"{stem}#{n}" if len(parts) > 1 else stem].append(part)
        out = []
        for texts in groups.values():
            text = "; ".join(texts)
            v = sorted({q[0] for q, _r, _a in find_quantities(text) if q[1] == "V" and low <= q[0] <= high})
            pct = [q[0] for q, _r, _a in find_quantities(text) if q[1] == "%"] if "±" in text or "+/-" in text else []
            if len(v) == 1:
                d = v[0] * min(pct) / 100 if pct else 0.0
                out.append((v[0] - d, v[0], v[0] + d))
            elif len(v) in (2, 3) and v[-1] <= 1.3 * v[0]:
                out.append((v[0], v[1] if len(v) == 3 else (v[0] + v[1]) / 2, v[-1]))
            else:
                out += [(x, x, x) for x in v]
        return list(dict.fromkeys(out))

    def _accuracy(self, specs: dict[str, str]) -> float | None:
        """Eşik / referans doğruluğu (%), ayrı satırda verilmişse."""
        found = [q[0] for k, t in specs.items() if any(w in fold(k) for w in _THRESHOLD) and re.search(r"dogrulu|accuracy|tolerans|tolerance", fold(k))
                 for q, _r, _a in find_quantities(t) if q[1] == "%"]
        return min(found) if found else None

    def tolerance(self, ref: str) -> float | None:
        """Direncin toleransı (%), değer ya da tanım alanından."""
        c = self.parts[ref]
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", f"{c.get('tolerance') or ''} {c.get('value') or ''} {c.get('description') or ''}")
        return float(m.group(1).replace(",", ".")) if m else None

    def thresholds(self, ref: str) -> list[dict]:
        """Bölücülü pinlerin eşiği, kaynak gerilimi cinsinden: en düşük / tipik / en yüksek."""
        if ref in self._threshold_cache:
            return self._threshold_cache[ref]
        out, specs = [], self.specs(ref)
        for p in (self.parts.get(ref) or {}).get("pins") or []:
            d = self.dividers.get(f"{ref}.{p.get('pin')}")
            if not d:
                continue
            name = self.pin_name(ref, p)
            word = re.compile(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", re.I) if name else None
            alias = _pin_pattern(name)
            items = [("pin", t) for t in self._pin_texts(ref, p) if any(w in fold(t) for w in _THRESHOLD)]
            items += [(k, v) for k, v in specs.items() if word and word.search(k) and any(w in fold(k) for w in _THRESHOLD)
                      and not re.search(r"dogrulu|accuracy", fold(k))]
            ranges = self._ranges(items, 0.01, 10)
            if alias:                                            # "VUV(th)", "Undervoltage comparator", "UV > typ"
                ranges += self._ranges([(k, t) for k, t in specs.items() if alias.search(fold(k)) and not _NOT_THRESHOLD.search(fold(k))], 0.3, 6)
            accuracy, x = self._accuracy(specs), d["factor"] - 1
            tol = [self.tolerance(r) for r in d["resistors"]]
            t = max(tol) / 100 if tol and None not in tol else 0.0
            base = re.sub(r"[^a-z]", "", fold(name))
            kind = next((k for k in ("uv", "ov") if base.startswith(k) or base.endswith(k)), "fb" if base.startswith(("fb", "vfb", "adj")) else "")
            for lo, typ, hi in dict.fromkeys(ranges):
                if lo == hi and accuracy:
                    lo, hi = typ * (1 - accuracy / 100), typ * (1 + accuracy / 100)
                out.append({"pin": f"{ref}.{p.get('pin')}", "name": name, "rail": d["rail"], "kind": kind, "at_pin": typ, "typ": typ * d["factor"],
                            "low": lo * (1 + x * (1 - t) / (1 + t)), "high": hi * (1 + x * (1 + t) / (1 - t)), "resistor_tolerance": bool(t)})
        uniq = {}
        for item in out:                                         # aynı eşik birden çok yazımdan geldiyse toleransı bilinen kalır
            key = (item["pin"], round(item["at_pin"], 4))
            if key not in uniq or item["high"] - item["low"] > uniq[key]["high"] - uniq[key]["low"]:
                uniq[key] = item
        self._threshold_cache[ref] = list(uniq.values())
        return self._threshold_cache[ref]

    def current_limits(self) -> list[dict]:
        out = []
        for s in self.senses:
            items = [(k, t) for k, t in self.specs(s["ic"]).items() if any(w in fold(k) for w in _SENSE)]
            t = (self.tolerance(s["resistor"]) or 0) / 100
            for lo, typ, hi in self._ranges(items, 0.001, 0.5):
                out.append({**s, "at_pin": typ, "typ": typ / s["ohm"], "low": lo / s["ohm"] / (1 + t), "high": hi / s["ohm"] / (1 - t)})
        return out

    def computed(self, ref: str) -> list[str]:
        """Bölücü ve akım algılama direncinden, datasheet eşiğiyle hesaplanan koruma/etkinleştirme/çıkış seviyeleri."""
        out = []

        def spread(x, unit) -> str:
            show = volts if unit == "V" else lambda v: fmt(round(v, 3), unit)
            if x["high"] - x["low"] <= 1e-6 * x["typ"]:
                return ""
            pct = max(x["high"] - x["typ"], x["typ"] - x["low"]) / x["typ"] * 100
            return f", toleransla {show(x['low'])} - {show(x['high'])}, yani ± {pct:.1f} % (hesaplanan)"
        found = self.thresholds(ref)
        for p in (self.parts.get(ref) or {}).get("pins") or []:
            pin = f"{ref}.{p.get('pin')}"
            d = self.dividers.get(pin)
            if not d:
                continue
            mine = [x for x in found if x["pin"] == pin][:4]
            out.append(f"{pin} ({self.pin_name(ref, p) or 'adsız'}): {', '.join(d['resistors'])} bölücüsü, {d['rail']} = pin gerilimi × {d['factor']:.4g}"
                       + "".join(f"; eşik {fmt(x['at_pin'], 'V')} ise {d['rail']} = {fmt(x['typ'], 'V')} (hesaplanan){spread(x, 'V')}" for x in mine)
                       + ("; direnç toleransı verisi yok, tolerans yalnız eşikten" if mine and not mine[0]["resistor_tolerance"] and spread(mine[0], "V") else ""))
        limits = [x for x in self.current_limits() if x["ic"] == ref]
        for s in self.senses:
            if s["ic"] == ref:
                out.append(f"{s['resistor']} ({fmt(s['ohm'], 'Ω')}) {ref} akım algılama direnci, {s['nets'][0]} - {s['nets'][1]}"
                           + "".join(f"; eşik {fmt(x['at_pin'], 'V')} ise akım {fmt(x['typ'], 'A')} (hesaplanan){spread(x, 'A')}"
                                     for x in limits if x["resistor"] == s["resistor"]))
        return out

    # --- raylar ------------------------------------------------------------
    def rail_facts(self) -> list[dict]:
        tree = defaultdict(list)
        for t in (self.board.doc.get("test_knowledge") or {}).get("power_tree_code") or []:
            tree[t.get("rail")].append(t)
        def makers(net, seen=()):
            """Rayı gerçekten üreten parçalar; ferrit/sigorta/köprü ise geldiği rayın üreticileri."""
            found = []
            for t in tree.get(net, []):
                kind = fold(str(t.get("source_kind") or ""))
                if not t.get("source") or "konnektor" in kind:
                    continue
                if "filtre" in kind and t.get("input_rail") and t["input_rail"] not in seen:
                    found += makers(t["input_rail"], (*seen, net))
                else:
                    found.append(t["source"])
            return found
        feeds = defaultdict(list)                                # ray -> ondan üretilen raylar
        for t in (self.board.doc.get("test_knowledge") or {}).get("power_tree_code") or []:
            kind = fold(str(t.get("source_kind") or ""))
            if t.get("input_rail") and t.get("rail") != t.get("input_rail") and "filtre" not in kind and "konnektor" not in kind:
                feeds[t["input_rail"]].append(str(t["rail"]).lstrip("/"))
        out = []
        for net, r in self.rails.items():
            if net in self.grounds:
                continue
            sources = [t for t in tree.get(net, []) if t.get("source")]
            from_connector = [t for t in sources if "konnektor" in fold(str(t.get("source_kind") or ""))]
            made = [t for t in sources if t not in from_connector]
            ext = sorted(set(self.external.get(net, [])), key=natural)
            reference = [p for p in ext if p.split(" ")[0].rpartition(".")[0] in self.reference_connectors]
            if reference and (makers(net) or len(reference) < len(ext)):      # debug konnektöründeki besleme pini çıkış değil, referanstır
                ext = [p for p in ext if p not in reference]
            role = "board_input" if ext and not makers(net) else "board_output" if ext else "internal"
            nominal, guessed = r.get("nominal_voltage"), False
            if not isinstance(nominal, (int, float)) or not nominal:
                nominal = next((x for t in made if isinstance(
                    x := (self.parts.get(t["source"], {}).get("regulator_analysis") or {}).get("expected_output"), (int, float))), None)
                if nominal is None:                              # geri besleme bölücüsünden çıkış gerilimi
                    nominal = next((x["typ"] for t in made for x in self.thresholds(t["source"]) if x["kind"] == "fb" and x["rail"] == net), None)
                if nominal is None:
                    nominal, guessed = voltage_from_name(net), True
            out.append({
                "net": net, "voltage": fmt(nominal, "V") or "TBD", "role": role,
                **({"voltage_from_name": True} if guessed and nominal else {}),
                "connector_pins": ext[:8],
                "produced_by": [{"part": t["source"], "from_rail": t.get("input_rail"), "how": t.get("expression")}
                                for t in made],
                **({"reference_pins": reference} if reference else {}),
                **({"also_feeds": list(dict.fromkeys(feeds[net]))} if feeds.get(net) else {})})
        return out

    def exists(self, ref: str) -> bool:
        """Dayanak gerçek mi: parça, parça.pin, net ya da blok."""
        ref = ref.strip()
        if ref in self.parts or ref in self.nets or f"/{ref}" in self.nets:
            return True
        if any(ref == b.get("block_id") for b in self.board.blocks):
            return True
        part, _, pin = ref.rpartition(".")
        return part in self.parts and any(str(p.get("pin")) == pin for p in self.parts[part].get("pins") or [])


def _solve(nodes, edges, tops, grounds, target) -> float | None:
    """Üst ray 1 V, toprak 0 V iken hedef düğümün gerilimi."""
    index, n = {x: i for i, x in enumerate(nodes)}, len(nodes)
    a = [[0.0] * (n + 1) for _ in range(n)]
    for x, y, r, _ref in edges:
        for me, other in ((x, y), (y, x)):
            if me not in index:
                continue
            i, g = index[me], 1 / r
            a[i][i] += g
            if other in index:
                a[i][index[other]] -= g
            elif other in tops:
                a[i][n] += g
            elif other not in grounds:
                return None
    for i in range(n):
        p = max(range(i, n), key=lambda k: abs(a[k][i]))
        if abs(a[p][i]) < 1e-15:
            return None
        a[i], a[p] = a[p], a[i]
        for k in range(n):
            if k != i:
                f = a[k][i] / a[i][i]
                a[k] = [u - f * v for u, v in zip(a[k], a[i])]
    return a[index[target]][n] / a[index[target]][index[target]]
