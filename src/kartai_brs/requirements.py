"""BRS maddeleri: ortak veri yapısı ve karttan kodla yazılan arayüz maddeleri (model çağrılmaz)."""
from __future__ import annotations

from dataclasses import dataclass, field

from .board import Board, natural

PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
STATUS_LABELS = {PENDING: "Onay bekliyor", APPROVED: "Onaylandı", REJECTED: "Çıkarıldı"}


@dataclass
class Requirement:
    section: str                     # başlık metni (numara yeniden sıralanabildiği için)
    text: str
    kind: str = "Requirement"        # Requirement | Information
    basis: str = ""                  # Notes sütunu: kartın dayanağı
    flag: str = ""                   # kullanıcının bakması gereken neden ("kapasiteden türetildi, onayla")
    caption: str = ""                # tablo başlığı
    table: list[list[str]] = field(default_factory=list)
    status: str = PENDING
    edited: bool = False
    rule: str = ""                   # dayandığı Excel satırı ("R12"); boşsa kod ya da genel kalıp


_T = {
    "connectors": ("The board shall provide the connectors listed in the table \"{cap}\".",
                   "Kart, \"{cap}\" tablosunda listelenen konnektörleri içermelidir."),
    "list_cap": ("{board} Connector List", "{board} Konnektör Listesi"),
    "pinout": ("The {ref} connector shall have the pin assignment given in the table \"{cap}\".",
               "{ref} konnektörünün pin atamaları \"{cap}\" tablosundaki gibi olmalıdır."),
    "pin_cap": ("{ref} Connector Pinout", "{ref} Konnektörü Pin Tablosu"),
    "points": ("The board shall provide the test points listed in the table \"{cap}\".",
               "Kart, \"{cap}\" tablosunda listelenen test noktalarını içermelidir."),
    "tp_cap": ("{board} Test Points", "{board} Test Noktaları"),
    "h_tp": (["Test Point", "Signal", "Expected DC Voltage"], ["Test Noktası", "Sinyal", "Beklenen DC Gerilim"]),
    "nc": ("Not connected", "Bağlı değil"),
    "h_list": (["Connector", "Part Number", "Description", "Pin Count"],
               ["Konnektör", "Parça Numarası", "Tanım", "Pin Sayısı"]),
    "h_pin": (["Pin", "Signal", "Type"], ["Pin", "Sinyal", "Tür"]),
    "power": ("Power", "Besleme"), "ground": ("Ground", "Toprak"), "signal": ("Signal", "Sinyal"),
}


def _t(key: str, lang: str):
    return _T[key][1 if lang == "tr" else 0]


def interface_requirements(board: Board, lang: str = "en") -> list[Requirement]:
    """Konnektör listesi ve pinout tabloları. Bağlantılar analiz dosyasından aynen alınır."""
    connectors = board.connectors
    rails = {r.get("net"): r for r in board.rails}
    cap = _t("list_cap", lang).format(board=board.name)
    out = [] if not connectors else [Requirement(
        "Mechanical Interface Requirements", _t("connectors", lang).format(cap=cap), basis="Netlist", caption=cap,
        table=[_t("h_list", lang)] + [[str(c.get("refdes")), str(c.get("mpn") or "TBD"),
                                      str(c.get("description") or c.get("type") or "TBD"),
                                      str(len(c.get("pins") or []))] for c in connectors],
        flag="" if all(c.get("mpn") for c in connectors) else "Parça numarası olmayan konnektör var")]
    for c in connectors:
        ref, rows = str(c.get("refdes")), []
        pins = sorted(c.get("pins") or [], key=lambda p: natural(p.get("pin")))
        for p in pins:
            net = p.get("net")
            rail = rails.get(net)
            kind = "" if not net else _t("signal" if rail is None else
                                         "ground" if rail.get("type") == "ground" else "power", lang)
            rows.append([str(p.get("pin")), str(net).lstrip("/") if net else _t("nc", lang), kind])
        auto = sum(1 for p in pins if "$" in str(p.get("net") or ""))
        cap = _t("pin_cap", lang).format(ref=ref)
        out.append(Requirement(
            "Electrical Interface Requirements", _t("pinout", lang).format(ref=ref, cap=cap),
            basis=f"Netlist: {ref}", caption=cap, table=[_t("h_pin", lang)] + rows,
            flag=f"{auto} pinin sinyal adı otomatik net adı, anlamlı ad yazın" if auto else ""))
    points = (board.doc.get("test_knowledge") or {}).get("test_points") or []
    points = sorted((p for p in points if isinstance(p, dict) and p.get("refdes") and p.get("net")), key=lambda p: natural(p["refdes"]))
    if points:
        cap = _t("tp_cap", lang).format(board=board.name)
        out.append(Requirement(
            "TESTABILITY REQUIREMENTS", _t("points", lang).format(cap=cap), basis="Netlist", caption=cap,
            table=[_t("h_tp", lang)] + [[str(p["refdes"]), str(p["net"]).lstrip("/"),
                                         f"{p['expected_voltage']:g} V" if isinstance(p.get("expected_voltage"), (int, float))
                                         else "-"] for p in points]))
    return out
