"""Karttan kodla çıkarılan kesin bilgiler: dış konnektöre ulaşan hatlar, rayların kaynağı, gerilim bölücüler ve akım
algılama dirençleri. Modele hazır verilir; model bağlantı aramaz, hesap yapmaz."""
from __future__ import annotations

import re
from collections import defaultdict

from .board import Board, natural
from .datasheets.loader import Datasheet
from .quantity import find_quantities, fmt, parse_ohm
from .text import fold

SERIES_MAX_OHM = 1_000               # konnektörle arasında bu kadar seri direnç olan hat dışarıdan erişilir sayılır
_SHORT_PREFIX = re.compile(r"^(FB|IND|L|F)\d")
_SHORT_TYPE = ("ferrit", "inductor", "bobin", "bead", "fuse", "sigorta")
_THRESHOLD = ("esik", "threshold", "referans", "reference")
# Pin adı ile datasheet'teki yazımı farklı olabilir: UV pini, "Undervoltage comparator threshold", "VUV(th)"
_PIN_WORDS = (("uv", r"uv|under[- ]?volt|dusuk gerilim"), ("ov", r"(?<![a-z])v?ov(?!er)|ovlo|over[- ]?volt|asiri gerilim"),
              ("en", r"\b(en|enable|etkinlestirme|run|shdn|shutdown)\b"), ("run", r"\b(run|en|enable)\b"), ("shdn", r"shdn|shutdown|kapatma"),
              ("fb", r"\b(v?fb|v?ref|feedback|geri besleme|reference|referans)\b"), ("adj", r"\b(adj|ref|reference|referans)\b"))
_NOT_THRESHOLD = re.compile(r"hister|hyster|delay|gecikme|sure|akim|current|mutlak|absolute|clamp|cikis|output|sicaklik|dogruluk|accuracy|aralig|aralik|range|giris gerilimi|input voltage")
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
        return flat(ds.specs if ds and ds.specs else c.get("datasheet_specs") or {})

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
                out.append(f"{ref} {fmt(value, 'Ω')} {kind}, {other}")
        return out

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

    def computed(self, ref: str) -> list[str]:
        """Bölücü ve akım algılama direncinden, datasheet eşiğiyle hesaplanan koruma/etkinleştirme seviyeleri."""
        out, specs = [], self.specs(ref)
        for p in (self.parts.get(ref) or {}).get("pins") or []:
            d = self.dividers.get(f"{ref}.{p.get('pin')}")
            if not d:
                continue
            name = str(p.get("datasheet_name") or "")
            head = (f"{ref}.{p.get('pin')} ({name or 'adsız'}): {', '.join(d['resistors'])} bölücüsü, "
                    f"{d['rail']} = pin gerilimi × {d['factor']:.4g}")
            texts = [str(p.get(k)) for k in ("datasheet_electrical", "datasheet_details") if p.get(k)]
            word = re.compile(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", re.I) if name else None
            alias = _pin_pattern(name)
            texts += [f"{k}: {v}" for k, v in specs.items()
                      if word and word.search(k) and any(w in fold(k) for w in _THRESHOLD)]
            volts = {v for t in texts if any(w in fold(t) for w in _THRESHOLD)
                     for (v, unit), _r, _a in find_quantities(t) if unit == "V" and 0 < v < 10}
            if alias:                                            # "VUV(th)", "Undervoltage comparator", "UV > typ"
                volts |= {v for k, t in specs.items() if alias.search(fold(k)) and not _NOT_THRESHOLD.search(fold(k))
                          for (v, unit), _r, _a in find_quantities(t) if unit == "V" and 0.3 <= v <= 6}
            volts = sorted(volts)
            out.append(head + "".join(f"; eşik {fmt(v, 'V')} ise {d['rail']} = {fmt(v * d['factor'], 'V')} (hesaplanan)"
                                      for v in volts[:4]))
        for s in self.senses:
            if s["ic"] != ref:
                continue
            volts = sorted({v for k, t in specs.items() if any(w in fold(k) for w in _SENSE)
                            for (v, unit), _r, _a in find_quantities(t) if unit == "V" and 0 < v <= 0.5})
            out.append(f"{s['resistor']} ({fmt(s['ohm'], 'Ω')}) {ref} akım algılama direnci, {s['nets'][0]} - {s['nets'][1]}"
                       + "".join(f"; eşik {fmt(v, 'V')} ise akım {fmt(v / s['ohm'], 'A')} (hesaplanan)" for v in volts[:4]))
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
