"""Kartın blok şeması: konnektörler, onaylanan fonksiyonel bloklar ve aralarındaki arayüzler.

Bağlantılar netlistten kodla çıkarılır, model çizmez. Kart özeti (blokların adı, işlevi, sinyal akışı) yalnız var olan
bağlantıya yön ve ad verir; netlistte karşılığı olmayan bağlantı çizilmez. Kart içinde yalnız güç blokları arasındaki besleme gösterilir.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from .board import Board, natural
from .facts import SERIES_MAX_OHM, BoardFacts
from .outline import Section
from .text import fold

# Net adında ayrı bir sözcük olarak geçerse arayüzün adı sayılır.
_INTERFACES = {"CAN": "CAN", "CANH": "CAN", "CANL": "CAN", "CANFD": "CAN", "SPI": "SPI", "QSPI": "QSPI", "MOSI": "SPI",
               "MISO": "SPI", "SCLK": "SPI", "I2C": "I2C", "SDA": "I2C", "SCL": "I2C", "SMBUS": "SMBus", "PMBUS": "PMBus",
               "UART": "UART", "USART": "UART", "RS232": "RS-232", "RS422": "RS-422", "RS485": "RS-485", "USB": "USB",
               "ETH": "Ethernet", "ETHERNET": "Ethernet", "RGMII": "RGMII", "RMII": "RMII", "SGMII": "SGMII", "MDIO": "MDIO",
               "PCIE": "PCIe", "JTAG": "JTAG", "TCK": "JTAG", "TMS": "JTAG", "TDI": "JTAG", "TDO": "JTAG", "SWD": "SWD",
               "SWDIO": "SWD", "SWCLK": "SWD", "LVDS": "LVDS", "HDMI": "HDMI", "SATA": "SATA", "MIL1553": "MIL-STD-1553",
               "ARINC429": "ARINC 429", "DDR3": "DDR3", "DDR4": "DDR4", "EMMC": "eMMC"}
_INTERFACES |= {"MDI": "Ethernet", "TRD": "Ethernet", "GBE": "Ethernet", "GIGE": "Ethernet", "LAN": "Ethernet", "MDC": "MDIO",
                "MII": "MII", "GMII": "GMII", "SSTX": "USB", "SSRX": "USB", "ULPI": "ULPI", "A429": "ARINC 429", "ARINC": "ARINC 429", "DISPLAYPORT": "DisplayPort"}
# Bitişik yazılan adlar: USBDP, ETH0TXP, PCIE1TX…
_PREFIX = re.compile(r"(USB|ETHERNET|ETH(?=\d|TX|RX|MDI)|RGMII|SGMII|RMII|GMII|PCIE|SATA|HDMI|LVDS|MDI(?=\d|P|N))")
# Kondansatör ya da trafo üzerinden bağlanan hızlı arayüzler
_COUPLED = {"Ethernet", "USB", "SGMII", "PCIe", "SATA", "LVDS", "HDMI", "DisplayPort"}
_DIFFERENTIAL = {"RS-422", "RS-485", "CAN", "LVDS", "USB", "Ethernet", "MIL-STD-1553", "ARINC 429"}
_MAGNETIC = ("transform", "trafo", "magnetic", "manyetik", "choke", "common mode", "ortak mod", "balun")
_ALWAYS_KINDS = {"interface"}        # Başlıklar'da işaretli olmasa da bağlantısı varsa çizilen blok türü
MAX_LABEL = 26


@dataclass
class Node:
    id: str
    title: str
    detail: str = ""
    connector: bool = False
    column: int = 0                  # 0 konnektör | 1 blok | 2 ana blok | 3 blok | 4 konnektör


@dataclass
class Edge:
    a: str
    b: str
    label: str
    power: bool = False              # güç: a'dan b'ye ok
    nets: list[str] = field(default_factory=list)
    to_b: bool = False               # akış metnine göre yön; ikisi de False: yön bilinmiyor
    to_a: bool = False


@dataclass
class Diagram:
    nodes: list[Node]
    edges: list[Edge]


def interface_name(net: str) -> str:
    """Netin adından arayüz adı; tanınmıyorsa boş."""
    name = net.lstrip("/").upper().replace("RS-", "RS").replace("MIL-STD-", "MIL")
    for token in re.split(r"[^A-Z0-9]+", name):
        for t in (token, re.sub(r"\d+$", "", token)):
            if t in _INTERFACES:
                return _INTERFACES[t]
        m = _PREFIX.match(token)
        if m:
            return _INTERFACES[m.group(1)]
    return ""


def _label(nets: list[str], lang: str, known: dict[str, str]) -> str:
    named: dict[str, int] = defaultdict(int)
    rest = []
    for net in sorted(set(nets), key=natural):
        name = known.get(net) or interface_name(net)
        if name:
            named[name] += 1
        else:
            rest.append(net.lstrip("/"))
    if len(rest) > 1 or (rest and named) or any("$" in r for r in rest):
        rest = [f"{len(rest)} " + ("sinyal" if lang == "tr" else "signals" if len(rest) > 1 else "signal")]
    text = ", ".join([*named, *rest])
    return text if len(text) <= MAX_LABEL else text[:MAX_LABEL - 1] + "…"


def _is_magnetic(c: dict) -> bool:
    text = fold(f"{c.get('type') or ''} {c.get('description') or ''}")
    return len(c.get("pins") or []) >= 4 and any(w in text for w in _MAGNETIC)


def _is_capacitor(ref: str, c: dict) -> bool:
    return bool(re.match(r"C\d", ref)) or "capacit" in fold(str(c.get("type") or "")) or "kondansator" in fold(str(c.get("type") or ""))


def _pin_interfaces(f: BoardFacts) -> dict[str, str]:
    """Adı bir şey söylemeyen netler: entegre pininin datasheet adı (MDI0_P, USB_DP) ya da USB konnektörü."""
    out: dict[str, str] = {}
    for c in f.parts.values():
        usb = c.get("category") == "connector" and re.search(r"\busb", fold(f"{c.get('type') or ''} {c.get('description') or ''}"))
        for p in c.get("pins") or []:
            net, name = str(p.get("net") or ""), str(p.get("datasheet_name") or "")
            if not net or net in f.rails or interface_name(net):
                continue
            # "PA11/USB_DM" gibi çok işlevli pinin hangi işlevde olduğu bilinmez.
            found = interface_name(name) if c.get("category") == "ic" and "/" not in name else ""
            if found in _COUPLED:
                out[net] = found
            elif usb:
                out.setdefault(net, "USB")
    return out


def _groups(f: BoardFacts, known: dict[str, str], bridges: set[str]) -> list[set[str]]:
    """Birbirine bağlı sayılan sinyal netleri. Kısa devre sayılan parçadan ve küçük seri dirençten her zaman; kuplaj
    kondansatörü ve trafodan (``bridges``) yalnız hızlı arayüz hatlarında geçilir."""
    parent = {n: n for n in f.nets if n not in f.rails}

    def root(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    def coupled(nets) -> bool:
        return any((known.get(n) or interface_name(n)) in _COUPLED for n in nets)
    for ref, c in f.parts.items():
        nets = sorted({str(p["net"]) for p in c.get("pins") or [] if p.get("net")} & parent.keys())
        if not c.get("populated", True):
            continue
        if ref in bridges:
            if coupled(nets):
                for n in nets[1:]:
                    parent[root(n)] = root(nets[0])
            continue
        if len(c.get("pins") or []) != 2 or len(nets) != 2:
            continue
        r = f.ohm(ref)
        if f.is_short(ref) or r is not None and 0 < r <= SERIES_MAX_OHM or _is_capacitor(ref, c) and coupled(nets):
            parent[root(nets[0])] = root(nets[1])
    out = defaultdict(set)
    for n in parent:
        out[root(n)].add(n)
    return list(out.values())


def _texts(value) -> list[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [t for v in value for t in _texts(v)]
    return [value] if isinstance(value, str) else []


def _flows(board: Board, node_of: dict[str, str]) -> set[tuple[str, str]]:
    """Blokların sinyal akışı metnindeki "J1 → R5 → U3" zincirlerinden (kutu, kutu) yönleri."""
    out = set()
    for block in board.blocks:
        for text in _texts(block.get("signal_flow")):
            for line in re.split(r"[\n;]|\.\s", text):
                before: set[str] = set()
                for i, step in enumerate(re.split(r"→|⇒|-+>|=+>", line)):
                    here = {node_of[w] for w in re.findall(r"[A-Za-z]+[A-Za-z_]*\d+[A-Za-z]?", step) if w in node_of}
                    if i and here:
                        out |= {(a, b) for a in before for b in here if a != b}
                    before = here or before
    return out


def block_interface(block: dict) -> str:
    """Bloğun adı (yoksa işlevi) tek bir arayüzü anıyorsa o."""
    for key in ("name", "function"):
        text = str(block.get(key) or "").replace("RS-", "RS").replace("ARINC-", "ARINC").replace("MIL-STD-", "MIL")
        found = {n for w in re.findall(r"[A-Za-z0-9]+", text) if (w[:1].isupper()) and (n := interface_name(w))}
        if found:
            return found.pop() if len(found) == 1 else ""
    return ""


def build_diagram(board: Board, outline: list[Section], lang: str = "en") -> Diagram:
    f = BoardFacts(board)
    kinds = {str(b.get("block_id")): b.get("kind") for b in board.blocks}
    sections = {b: s for s in outline if s.functional and (s.include or any(kinds.get(x) in _ALWAYS_KINDS for x in s.block_ids))
                for b in s.block_ids}
    home: dict[str, str] = {}                                    # parça -> şemadaki kutu
    for block in board.blocks:
        s = sections.get(str(block.get("block_id")))
        for ref in block.get("components") or []:
            if s:
                home.setdefault(str(ref), s.title)
    for ref, c in f.parts.items():
        s = sections.get(str(c.get("block_id")))
        if s:
            home.setdefault(ref, s.title)
    active = {r for r, c in f.parts.items() if c.get("category") in ("ic", "discrete") and c.get("populated", True)
              and not f.is_short(r)}
    # Bloğunda başka etkin parça varsa trafo uç değil geçiştir; yoksa bloğun kendisi odur.
    magnetics = {r for r in active if _is_magnetic(f.parts[r])}
    working = {home.get(r) for r in active - magnetics}
    bridges = {r for r, c in f.parts.items() if c.get("populated", True) and c.get("category") != "connector" and _is_magnetic(c)
               and (r not in active or home.get(r) is None or home[r] in working)}
    active -= bridges
    connectors = {str(c["refdes"]): c for c in board.connectors}
    known = _pin_interfaces(f)

    nodes = {}
    for ref, c in connectors.items():
        nodes[ref] = Node(ref, ref, str(c.get("mpn") or ""), True)
    for s in {id(x): x for x in sections.values()}.values():
        ics = [f"{r} {f.parts[r].get('mpn') or ''}".strip() for r in sorted(f.parts, key=natural)
               if home.get(r) == s.title and f.parts[r].get("category") == "ic" and r in active]
        nodes[s.title] = Node(s.title, f"{s.number} {s.title}" if s.include else s.title, ", ".join(ics[:2]) + (f" +{len(ics) - 2}" if len(ics) > 2 else ""))

    guards = {r for r in active if re.search(r"\b(esd|tvs)\b", fold(f"{f.parts[r].get('type') or ''} {f.parts[r].get('description') or ''}"))}
    links: dict[tuple[str, str], list[str]] = defaultdict(list)
    for group in _groups(f, known, bridges):
        pins = [(ref, net) for net in group for ref, _p in f.net_pins.get(net, [])]
        ends = {ref for ref, _n in pins if ref in connectors} | {home[ref] for ref, _n in pins if ref in active and ref in home}
        if len(ends) < 2:
            continue
        plain = [n for n in group if "$" not in n] or list(group)
        name = min(plain, key=lambda n: (not (known.get(n) or interface_name(n)), -len(f.net_pins.get(n, [])), n))
        ends = sorted(ends)
        # Hatta blok varsa konnektörler birbirine değil bloğa bağlı gösterilir.
        blocks = [e for e in ends if e not in connectors]
        # Hattı yalnız ESD koruması olarak tutan blok araya girer: konnektörden ötesine ikinci çizgi çekilmez.
        busy = {home[ref] for ref, _n in pins if ref in active - guards and ref in home}
        shield = set(blocks) - busy if busy else set()
        for i, a in enumerate(ends):
            for b in ends[i + 1:]:
                if a in connectors and b in connectors and blocks:
                    continue
                if shield and (a in connectors and b in busy or b in connectors and a in busy):
                    continue
                links[(a, b)].append(name)
    flows = _flows(board, {**{r: home[r] for r in active if r in home}, **{r: r for r in connectors}})
    about: dict[str, set[str]] = defaultdict(set)
    for block in board.blocks:
        s = sections.get(str(block.get("block_id")))
        if s and (name := block_interface(block)):
            about[s.title].add(name)
    edges = []
    for (a, b), n in links.items():
        names = about[b] if a in connectors else about[a] if b in connectors else set()
        # Konnektörle blok arasındaki hatların hiçbiri adından tanınmıyorsa bloğun arayüzü yazılır.
        # Diferansiyel arayüzde yalnız çift hatlar: transceiver'ın lojik tarafı RS-422 değildir.
        paired = not names & _DIFFERENTIAL or any(re.search(r"(_[PNABHL]|(?<=[\dD])[PN]|(?<=CAN)[HL]|[+\-])$", x) for x in n)
        if len(set(n)) > 1 and len(names) == 1 and paired and not any(known.get(x) or interface_name(x) for x in n):
            label = next(iter(names))
        else:
            label = _label(n, lang, known)
        edges.append(Edge(a, b, label, nets=sorted(set(n), key=natural), to_b=(a, b) in flows, to_a=(b, a) in flows))

    power: dict[tuple[str, str], list[str]] = defaultdict(list)
    rails = f.rail_facts()
    made_in = {r["net"]: {home[p["part"]] for p in r["produced_by"] if home.get(p["part"])} for r in rails}
    pin_net = {f"{ref}.{p.get('pin')}": str(p.get("net")) for ref, c in connectors.items() for p in c.get("pins") or []}
    for rail in rails:
        ends = {p.split(" ")[0] for p in f.external.get(rail["net"], [])}
        refs = {p.rpartition(".")[0] for p in ends}
        for p in rail["produced_by"]:                            # kart içindeki güç zinciri: bir bloğun ürettiğini öbürü çevirir
            for a in made_in.get(str(p["from_rail"]), ()):
                b = home.get(p["part"])
                if b and a != b and p["from_rail"] not in power[(a, b)]:
                    power[(a, b)].append(p["from_rail"])
        makers = {home[p["part"]] for p in rail["produced_by"] if home.get(p["part"])}
        if rail["role"] == "board_input":
            blocks = {home[r] for r, _p in f.net_pins.get(rail["net"], []) if r in active and r in home}
            for end in sorted(ends):
                for b in blocks:                                 # sigorta/ferrit sonrası değil, konnektördeki ad
                    if pin_net[end] not in power[(end.rpartition(".")[0], b)]:
                        power[(end.rpartition(".")[0], b)].append(pin_net[end])
        elif rail["role"] == "board_output":
            for ref in refs:
                for b in makers:
                    power[(b, ref)].append(rail["net"])
    volts = {r["net"]: r["voltage"] for r in rails}
    for (a, b), nets in power.items():
        if not nets:
            continue
        values = list(dict.fromkeys(volts.get(n, "TBD") for n in nets))
        text = nets[0].lstrip("/") if len(nets) == 1 else ", ".join(values)
        edges.append(Edge(a, b, text if len(text) <= MAX_LABEL else text[:MAX_LABEL - 1] + "…", True, nets))
    linked = {x for e in edges for x in (e.a, e.b)}
    for s in sections.values():
        if not s.include and s.title not in linked:
            nodes.pop(s.title, None)
    d = Diagram(list(nodes.values()), sorted(edges, key=lambda e: (e.power, natural(e.a), natural(e.b))))
    _place(d)
    return d


def _place(d: Diagram) -> None:
    """En çok bağlantılı blok ortaya, öbür bloklar iki yanına, konnektörler bağlı oldukları bloğun tarafına."""
    near: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for e in d.edges:
        weight = max(len(e.nets), 1)
        near[e.a][e.b] += weight
        near[e.b][e.a] += weight
    blocks = [n for n in d.nodes if not n.connector]
    if not blocks:
        for i, n in enumerate(d.nodes):
            n.column = 0 if i < (len(d.nodes) + 1) // 2 else 4
        return
    connectors = {n.id: n for n in d.nodes if n.connector}
    hub = max(blocks, key=lambda n: (len([x for x in near[n.id] if x not in connectors]), len(near[n.id])))
    hub.column = 2
    side: dict[str, int] = {}
    load = {1: 0, 3: 0}
    todo = sorted((b for b in blocks if b is not hub), key=lambda b: (-len(near[b.id]), natural(b.id)))
    for b in todo:
        own = sum(1 for c in connectors if c in near[b.id])
        pull = {s: sum(near[b.id][x] > 0 for x, at in side.items() if at == s) for s in (1, 3)}
        b.column = side[b.id] = min((1, 3), key=lambda s: (load[s] - 2 * pull[s], s))
        load[b.column] += 1 + own
    count = {0: 0, 4: 0}
    for c in sorted(connectors.values(), key=lambda c: (all(x not in side for x in near[c.id]), natural(c.id))):
        score = {0: 0, 4: 0}
        for x, w in near[c.id].items():
            if x in side:
                score[0 if side[x] == 1 else 4] += w
        c.column = min((0, 4), key=lambda s: (-score[s], count[s], s))
        count[c.column] += 1


# --- yerleşim ----------------------------------------------------------------
BOX_W, PORT, STUB, TRACK, GAP, MARGIN, HEAD = 150, 21, 112, 8, 22, 10, 58


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float
    node: Node | None = None         # None: uzun çizginin sütundan geçtiği yer


@dataclass
class Line:
    points: list[tuple[float, float]]
    edge: Edge
    label: tuple[float, float] | None = None     # etiketin sol kenarı, çizginin y'si
    room: float = STUB                           # etiket payı
    end_arrow: bool = False
    start_arrow: bool = False


@dataclass
class Layout:
    width: float
    height: float
    boxes: list[Box]
    lines: list[Line]


def layout(d: Diagram) -> Layout:
    """Sütunlu yerleşim. Çizgiler yalnız sütun aralarında döner; kutuların üstünden geçmez."""
    used = sorted({n.column for n in d.nodes})
    index = {c: i for i, c in enumerate(used)}
    columns: list[list[str]] = [[] for _ in used]
    nodes = {n.id: n for n in d.nodes}
    for n in sorted(d.nodes, key=lambda n: natural(n.id)):
        columns[index[n.column]].append(n.id)
    layer = {n.id: index[n.column] for n in d.nodes}
    # Parça: iki komşu (ya da aynı) sütun arasındaki çizgi. Uzun bağlantı aradaki sütunlardan ara nokta ile geçer.
    pieces: list[tuple[str, str, Edge]] = []
    for k, e in enumerate(d.edges):
        a, b = (e.a, e.b) if layer[e.a] <= layer[e.b] else (e.b, e.a)
        at = a
        for i in range(layer[a] + 1, layer[b]):
            mid = f"\0{k}.{i}"
            columns[i].append(mid)
            layer[mid] = i
            pieces.append((at, mid, e))
            at = mid
        pieces.append((at, b, e))
    linked = defaultdict(list)
    for a, b, _e in pieces:
        linked[a].append(b)
        linked[b].append(a)

    # Sütun içi sıra: komşuların ortalama sırasına göre birkaç geçiş.
    for sweep in range(12):
        order = range(len(columns)) if sweep % 2 == 0 else reversed(range(len(columns)))
        for i in order:
            pos = {n: (j + 0.5) / len(col) for col in columns for j, n in enumerate(col)}

            def rank(n):
                near = [pos[m] for m in linked[n]]
                return sum(near) / len(near) if near else pos[n]
            columns[i].sort(key=lambda n: (rank(n), pos[n]))

    # Her çizgi ucunun kutunun hangi yanından çıktığı. Aynı sütundakiler sağdan döner.
    ports: dict[tuple[str, str], list[int]] = defaultdict(list)          # (kutu, "L"/"R") -> parça sıraları
    for k, (a, b, _e) in enumerate(pieces):
        ports[(a, "R")].append(k)
        ports[(b, "R" if layer[a] == layer[b] else "L")].append(k)
    height = {n: (HEAD if n in nodes else 0) for n in layer}
    for n in nodes:
        most = max(len(ports[(n, "L")]), len(ports[(n, "R")]))
        height[n] = max(HEAD, most * PORT + 12)
    for n in layer:
        if n not in nodes:
            height[n] = PORT
    total = [sum(height[n] for n in col) + GAP * (len(col) - 1) for col in columns]
    tall = max(total, default=0)
    top, y0 = MARGIN, {}
    for col, size in zip(columns, total):
        y = top + (tall - size) / 2
        for n in col:
            y0[n] = y
            y += height[n] + GAP

    center = {n: y0[n] + height[n] / 2 for n in layer}
    port_y: dict[tuple[int, str], float] = {}
    for (n, _side), ks in ports.items():
        ks.sort(key=lambda k: (center[pieces[k][1] if pieces[k][0] == n else pieces[k][0]], k))
        start = center[n] - (len(ks) - 1) * PORT / 2
        for j, k in enumerate(ks):
            port_y[(k, n)] = start + j * PORT

    # Sütun aralıkları: etiket payı + her dönen çizgiye ayrı düşey hat.
    gutters: list[list[int]] = [[] for _ in columns]
    for k, (a, b, _e) in enumerate(pieces):
        gutters[layer[a]].append(k)
    x, xs, track_x = MARGIN, [], {}
    stubs = {i: min(STUB, max([34.0] + [22 + 7.4 * len(pieces[k][2].label) for k in ks if not pieces[k][0].startswith("\0")]))
             for i, ks in enumerate(gutters)}                    # etiket payı en uzun etiket kadar
    for i in range(len(columns)):
        xs.append(x)
        x += BOX_W
        if not gutters[i]:
            continue
        def turn(k):
            a, b, _e = pieces[k]
            y1, y2 = port_y[(k, a)], port_y[(k, b)]
            if layer[a] == layer[b]:
                return (1, abs(y2 - y1))
            return (0, -y1) if y2 > y1 else (0, y1)
        for j, k in enumerate(sorted(gutters[i], key=turn)):
            track_x[k] = x + stubs[i] + 6 + j * TRACK
        x += stubs[i] + 12 + len(gutters[i]) * TRACK + 12
    boxes = [Box(xs[layer[n]], y0[n], BOX_W, height[n], nodes[n]) for n in nodes]

    joined: dict[int, list[tuple[str, str, int]]] = defaultdict(list)
    for k, (a, b, e) in enumerate(pieces):
        joined[id(e)].append((a, b, k))
    lines = []
    for e in d.edges:
        points: list[tuple[float, float]] = []
        for a, b, k in joined[id(e)]:
            y1, y2 = port_y[(k, a)], port_y[(k, b)]
            end = xs[layer[b]] + (BOX_W if layer[a] == layer[b] else 0)
            points += [(xs[layer[a]] + BOX_W, y1), (track_x[k], y1), (track_x[k], y2), (end, y2)]
        first = joined[id(e)][0]
        label = (points[0][0] + 5, points[0][1])
        if first[0] != e.a:
            points.reverse()
        lines.append(Line(points, e, label, stubs[layer[first[0]]], e.power or e.to_b, e.to_a))
    width = max([b.x + b.w for b in boxes] + [p[0] for li in lines for p in li.points], default=0) + MARGIN
    return Layout(width, tall + 2 * MARGIN, boxes, lines)


# --- çizim --------------------------------------------------------------------
def render_png(d: Diagram, scale: float = 3.0) -> tuple[bytes, float, float]:
    """PNG ve çizim boyutu (birim). QGuiApplication kurulu olmalı; arka plan iş parçacığında çalışabilir."""
    from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPolygonF

    at = layout(d)
    scale = min(scale, 12_000 / max(at.width, at.height, 1))
    image = QImage(max(int(at.width * scale), 1), max(int(at.height * scale), 1), QImage.Format_RGB32)
    image.fill(QColor("white"))
    p = QPainter(image)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    p.scale(scale, scale)

    def font(size: float, bold: bool = False) -> QFont:
        f = QFont("Calibri")
        f.setStyleHint(QFont.SansSerif)
        f.setPixelSize(int(size))
        f.setBold(bold)
        return f
    ink, blue, red = QColor("#263238"), QColor("#1F3864"), QColor("#B23A1E")
    for line in at.lines:
        color = red if line.edge.power else QColor("#5B6B7F")
        p.setPen(QPen(color, 1.8 if line.edge.power else 1.2, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(*q) for q in line.points]))
        heads = [(line.points[-1], line.points[-2])] if line.end_arrow else []
        heads += [(line.points[0], line.points[1])] if line.start_arrow else []
        for (x, y), inner in heads:
            back = 8 if inner[0] > x else -8
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPolygon(QPolygonF([QPointF(x, y), QPointF(x + back, y - 4), QPointF(x + back, y + 4)]))
    p.setFont(font(13))
    for line in at.lines:
        x, y = line.label
        x += 6 if line.end_arrow or line.start_arrow else 0                   # ok ucuyla çakışmasın
        metrics = QFontMetricsF(p.font())
        text = metrics.elidedText(line.edge.label, Qt.ElideRight, line.room - (14 if line.end_arrow or line.start_arrow else 8))
        box = QRectF(x, y - 8, metrics.horizontalAdvance(text) + 5, 16)
        p.fillRect(box, QColor("white"))
        p.setPen(red if line.edge.power else ink)
        p.drawText(box, Qt.AlignCenter, text)
    for b in at.boxes:
        rect = QRectF(b.x, b.y, b.w, b.h)
        p.setPen(QPen(QColor("#6B7280") if b.node.connector else blue, 1.4))
        p.setBrush(QColor("#ECEFF3") if b.node.connector else QColor("#DCE6F5"))
        p.drawRoundedRect(rect, 4, 4)
        inner = rect.adjusted(7, 4, -7, -4)
        p.setPen(ink if b.node.connector else blue)
        title, small = font(14, True), font(12)
        flags = Qt.AlignHCenter | Qt.TextWordWrap
        need = min(QFontMetricsF(title).boundingRect(inner, flags, b.node.title).height(), 36)
        detail = QFontMetricsF(small).elidedText(b.node.detail, Qt.ElideRight, inner.width())
        y = b.y + (b.h - need - (14 if detail else 0)) / 2
        p.setFont(title)
        p.drawText(QRectF(inner.x(), y, inner.width(), need), flags, b.node.title)
        if detail:
            p.setFont(small)
            p.setPen(ink)
            p.drawText(QRectF(inner.x(), y + need, inner.width(), 15), Qt.AlignCenter, detail)
    p.end()
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data()), at.width, at.height
