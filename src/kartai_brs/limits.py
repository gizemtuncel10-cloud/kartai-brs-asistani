"""Kart seviyesi denetimler: entegrenin datasheet değeri kartın değeri değildir. Aynı hattaki öbür parçaların gerilim sınırı,
konnektörle entegre arasındaki seri direnç, paylaşılan akım ve hiçbir maddede geçmeyen konnektör hatları."""
from __future__ import annotations

import re
from collections import defaultdict

from .board import natural
from .facts import BoardFacts
from .quantity import find_quantities, fmt, known, pool_of
from .text import fold

_VOLT = re.compile(r"gerilim|voltage|\b(?:vcc|vin|vdd|vds|vdss|vs|v\(br\)dss|bvdss)\b|absolute|mutlak")
_RATING = re.compile(r"absolute|mutlak|\b(?:vds|vdss|v\(br\)dss|bvdss)\b|aralig|aralik|range|calisma|operating|besleme|supply|maks|max|dayan|withstand|ters|reverse|giris gerilimi|input voltage")
_NOT_RATING = re.compile(r"esik|threshold|cikis|output|dogrulu|accuracy|hata|error|dusum|drop|seviye|level|ortak mod|common|dalgalanma|ripple|\besd\b|gate|kapi\b|vgs")
_REVERSE = re.compile(r"ters|reverse")
_NEGATIVE = re.compile(r"(?<![\w.])[-−–]\s?\d+(?:[.,]\d+)?\s*V")
_CAPACITY_NOT = re.compile(r"giris|input|kisa devre|short|limit|sinir|algilama|sense|besleme|supply|quiescent|kaynak akimi")
_LOAD = re.compile(r"\b(?:max(?:imum)? load|loaded|load of|deliver|capable of|sourcing|sinking|supply up to)\b|yük|sağla|verebil|çekebil", re.I)
_CURRENT = re.compile(r"akim|current")
_INPUT = re.compile(r"\binputs?\b|giriş", re.I)
_BEHAVIOUR = ((re.compile(r"\bLEDs?\b"), re.compile(r"blink|yanip|led (davran|mod|gorev|function)|aktivite|activity"), "LED davranışı"),
              (re.compile(r"\binterrupt\b|\bkesme\b", re.I), re.compile(r"(kesme|interrupt)\w* (kayna|neden|source|event)|link (status|durum)"), "Kesme koşulu"))


def _stem(name: str) -> str:
    """Aynı ailenin netleri: A429_RX1_A -> A429_RX#"""
    return re.sub(r"\d+", "#", re.sub(r"(?:_[PNABHL]|(?<=[\dD])[PNAB])$", "", name.lstrip("/")))


class Limits:
    def __init__(self, facts: BoardFacts) -> None:
        self.f = facts
        self.direct = {str(p["net"]) for c in facts.board.connectors for p in c.get("pins") or [] if p.get("net")}

    # --- hat üzerindeki parçaların gerilim sınırı ----------------------------
    def _joined(self, net: str) -> set[str]:
        """Sigorta, ferrit ve akım algılama direncinin iki yanı aynı gerilimi görür."""
        seen, todo = {net}, [net]
        while todo:
            for ref, other in self.f._two_pin.get(todo.pop(), []):
                r = self.f.ohm(ref)
                if other not in seen and other in self.f.rails and other not in self.f.grounds \
                        and (self.f.is_short(ref) or r is not None and r < 1):
                    seen.add(other)
                    todo.append(other)
        return seen

    def ratings(self, net: str) -> dict[str, dict]:
        """Hatta doğrudan bağlı entegre ve transistörler: {"max": V | None, "reverse": bool, "lines": [...]}"""
        out: dict[str, dict] = {}
        for n in sorted(self._joined(net)):
            for ref, _pin in self.f.net_pins.get(n, []):
                c = self.f.parts[ref]
                if c.get("category") not in ("ic", "discrete") or self.f.is_short(ref) or ref in out:
                    continue
                tops, reverse, lines = [], None, []
                for key, value in self.f.specs(ref).items():
                    k = fold(key)
                    if not _VOLT.search(k) or not _RATING.search(k) or _NOT_RATING.search(k):
                        continue
                    if not self.about_net(ref, k, self._joined(net)):
                        continue                                 # başka pinin sınırı ("Absolute Maximum > UV, OV: 6 V")
                    volts = volts_in_order = [q[0] for q, _r, _a in find_quantities(value) if q[1] == "V"]
                    if not volts:
                        continue
                    lines.append(f"{key}: {value}")
                    if _REVERSE.search(k):
                        reverse = max(volts)
                    else:
                        tops.append(max(volts))
                        if re.match(r"\s*[-−–±]\s?\d", value):      # "9 V - 80 V" aralığındaki çizgi eksi değildir
                            reverse = max(reverse or 0, volts_in_order[0])
                out[ref] = {"max": max(tops) if tops else None, "reverse": reverse, "lines": lines}
        return out

    def about_net(self, ref: str, key: str, nets: set[str]) -> bool:
        """Datasheet satırı (fold edilmiş) bir pinin adını anıyorsa, o pin bu netlerden birinde mi."""
        c = self.f.parts[ref]
        if c.get("category") != "ic":
            return True
        here = {fold(self.f.pin_name(ref, p)) for p in c.get("pins") or [] if str(p.get("net")) in nets}
        others = {fold(self.f.pin_name(ref, p)) for p in c.get("pins") or []} - here - {""}
        words = set(re.findall(r"[a-z0-9_+]+", key))
        return not words & others or bool(words & here)

    def input_limits(self) -> dict[str, list[str]]:
        """Karta giren her ray için modele verilen sınırlar."""
        return {r["net"]: [f"{ref}: {'; '.join(x['lines']) or 'gerilim sınırı verisi yok'}"
                           for ref, x in sorted(self.ratings(r["net"]).items(), key=lambda i: natural(i[0]))]
                for r in self.f.rail_facts() if r["role"] == "board_input" and r["net"] in self.direct}

    def _nets_in(self, text: str) -> list[str]:
        return [n for n in sorted(self.f.nets, key=len, reverse=True)
                if re.search(rf"(?<![\w+]){re.escape(n.lstrip('/'))}(?!\w)", text)]

    def withstand_problems(self, text: str) -> list[str]:
        if not re.search(r"withstand|dayan", text, re.I):
            return []
        rails = [n for n in self._nets_in(text) if n in self.f.rails and n not in self.f.grounds]
        for n in rails:                                          # "28V_IN" adındaki 28 V değer değildir
            text = re.sub(rf"(?<!\w){re.escape(n.lstrip('/'))}(?!\w)", " ", text)
        volts = [q[0] for q, _r, _at in find_quantities(text) if q[1] == "V"]
        negative = [float(re.sub(r"[^\d.]", "", m.group(0).replace(",", "."))) for m in _NEGATIVE.finditer(text)]
        volts, out = [v for v in volts if v not in negative] or volts, []
        for n in rails:
            for ref, x in sorted(self.ratings(n).items(), key=lambda i: natural(i[0])):
                if volts and x["max"] is not None and max(volts) > x["max"] * 1.001:
                    out.append(f"{n}: {ref} allows only up to {fmt(x['max'], 'V')}")
                if negative and x["reverse"] and max(negative) > x["reverse"] * 1.001:
                    out.append(f"{n}: {ref} allows reverse voltage only up to -{fmt(x['reverse'], 'V')}")
        return out

    # --- konnektörle entegre arasındaki seri direnç --------------------------
    def series(self, ref: str) -> list[tuple[str, str]]:
        """(direnç, konnektördeki net)"""
        out = []
        for p in (self.f.parts.get(ref) or {}).get("pins") or []:
            net = str(p.get("net") or "")
            if not net or net in self.direct or net in self.f.rails:
                continue
            for r, other in self.f._two_pin.get(net, []):
                value = self.f.ohm(r)
                if value and value >= 10 and other in self.direct and other not in self.f.rails:
                    out.append((f"{r} {fmt(value, 'Ω')}", other))
        return out

    # --- maddeye konacak uyarılar --------------------------------------------
    def capacity(self, ref: str) -> str:
        """Çıkış akımı kapasitesini veren datasheet satırları."""
        return " ".join(v for k, v in self.f.specs(ref).items() if _CURRENT.search(fold(k)) and not _CAPACITY_NOT.search(fold(k)))

    def states_load(self, text: str) -> bool:
        return bool(_LOAD.search(text))

    def flags(self, text: str, basis: list[str]) -> list[str]:
        out, refs = [], list(dict.fromkeys(r for b in basis if (r := b if b in self.f.parts else b.rpartition(".")[0]) in self.f.parts))
        ics = [r for r in refs if self.f.parts[r].get("category") == "ic"]
        if re.search(r"withstand|dayan", text, re.I):
            unknown = [r for n in self._nets_in(text) if n in self.f.rails and n not in self.f.grounds
                       for r, x in self.ratings(n).items() if x["max"] is None]
            if unknown:
                out.append(f"Gerilim dayanımı bilinmeyen parça: {', '.join(dict.fromkeys(unknown))}")
            if _NEGATIVE.search(text):
                bare = [r for n in self._nets_in(text) if n in self.f.rails and n not in self.f.grounds for r, x in self.ratings(n).items()
                        if x["max"] is not None and not x["reverse"] and self.f.parts[r].get("category") == "ic"]
                if bare:
                    out.append(f"Ters gerilim dayanımı bilinmeyen parça: {', '.join(dict.fromkeys(bare))}")
        quantities = [q for q, _r, _a in find_quantities(text)]
        if _INPUT.search(text):
            named = {_stem(n) for n in self._nets_in(re.sub(r"\[(\d+):\d+\]", r"\1", text))} - {_stem(g) for g in self.f.grounds}
            for r in ics:
                if not any(q[1] in ("V", "Ω") and known(q, pool_of(" ".join(self.f.specs(r).values()))) for q in quantities):
                    continue
                specs = fold(" ".join(f"{k} {v}" for k, v in self.f.specs(r).items()))
                found = [x for x, net in self.series(r) if not named or _stem(net) in named]
                if found and not re.search(r"seri direnc|series resist", specs):
                    more = f" ve {len(found) - 1} direnç daha" if len(found) > 1 else ""
                    out.append(f"Konnektörle {r} arasında seri direnç var ({found[0]}{more}): entegrenin değeri konnektörde geçerli mi, kontrol edin")
        if self.states_load(text) and not re.search(r"\bincluding\b|dahil", text, re.I):
            for r in self.f.rail_facts():
                name = r["net"].lstrip("/")
                if r.get("also_feeds") and re.search(rf"(?<![\w+]){re.escape(name)}(?!\w)", text):
                    out.append(f"{name} kartta {', '.join(r['also_feeds'])} dönüştürücüsünü de besliyor; akım paylaşılır")
        for word, proof, name in _BEHAVIOUR:
            data = " ".join(f"{k} {v}" for r in ics for k, v in self.f.specs(r).items())
            data += " ".join(str(p.get("datasheet_details") or "") for r in ics for p in self.f.parts[r].get("pins") or [])
            if "TBD" not in text and word.search(text) and not proof.search(fold(data)):
                out.append(f"{name} kart verisinde yok, kontrol edin")
        return out

    # --- kapsam ----------------------------------------------------------------
    def uncovered(self, requirements) -> dict[str, list[str]]:
        """Pin tabloları dışında hiçbir maddede geçmeyen konnektör hatları (konnektör -> netler)."""
        def stem(name: str) -> str:
            name = name.lstrip("/")
            return name if name in rails else _stem(name)        # 3V3 ile 5V0 aynı aile değildir
        rails = {n.lstrip("/") for n in self.f.rails}
        texts = [q for q in requirements if q.kind == "Requirement" and not q.table]
        words = {stem(w) for q in texts for w in re.findall(r"[+A-Za-z0-9_]+", re.sub(r"\[\d+:\d+\]", "0", f"{q.text} {q.basis}"))}
        pins = {b for q in texts for b in re.findall(r"[\w]+\.\w+", q.basis)}
        out = defaultdict(list)
        for c in self.f.board.connectors:
            for p in c.get("pins") or []:
                net = str(p.get("net") or "")
                if net and net not in self.f.grounds and stem(net) not in words and f"{c['refdes']}.{p.get('pin')}" not in pins \
                        and "chassis" not in net.lower() and "$" not in net:
                    out[str(c["refdes"])].append(net.lstrip("/"))
        return {k: list(dict.fromkeys(v)) for k, v in out.items()}


def near_duplicates(requirements) -> list[tuple[int, int]]:
    """Aynı başlıkta aynı eylemi aynı sinyal ve değerlerle anlatan maddeler."""
    keys = []
    for q in requirements:
        names = frozenset(re.findall(r"\b(?=\w*[A-Z])\w*_\w+", q.text))
        words = {w for w in re.findall(r"[a-zğüşöçı]{4,}", q.text.lower())}
        verb = re.search(r"\bshall (?:not )?(\w+)", q.text)
        keys.append(((q.section, verb and verb.group(1)), names, frozenset(x for x, _r, _a in find_quantities(q.text)), words))
    out = []
    for i, a in enumerate(keys):
        for j in range(i + 1, len(keys)):
            b = keys[j]
            if a[:3] == b[:3] and a[1] and a[3] and len(a[3] & b[3]) / len(a[3] | b[3]) >= 0.3:
                out.append((i, j))
    return out
