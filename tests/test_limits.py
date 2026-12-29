from kartai_brs.board import Board
from kartai_brs.export import build_document
from kartai_brs.facts import BoardFacts
from kartai_brs.limits import Limits, near_duplicates
from kartai_brs.outline import build_outline
from kartai_brs.quantity import fmt
from kartai_brs.requirements import Requirement


def part(ref, cat, *nets, **kw):
    return {"refdes": ref, "category": cat, "populated": True, "pins": [{"pin": str(i), "net": n} for i, n in enumerate(nets, 1)], **kw}


def make(tmp_path):
    rail = lambda n, v: {"net": n, "type": "ground" if not v else "positive_supply", "nominal_voltage": v}  # noqa: E731
    return Board(tmp_path / "b.json", {
        "meta": {"board_name": "S"}, "blocks": [],
        "verified_rails": [rail("28V_IN", 28.0), rail("28V_S", 28.0), rail("5V0", 5.0), rail("3V3", 3.3), rail("GND", 0)],
        "components": [
            part("J1", "connector", "28V_IN", "GND", "IN_1", "SCK"), part("J2", "connector", "3V3", "JTAG_TCK", "GND"),
            part("J3", "connector", "5V0"), {**part("R1", "passive", "28V_IN", "28V_S"), "value": "10mR"},
            part("U1", "ic", "28V_IN", "5V0", datasheet_specs={"Çalışma gerilimi": "4 V - 80 V", "Çıkış akımı": "5 A", "Kısa devre akımı": "9 A"}),
            part("U2", "ic", "28V_S", datasheet_specs={"Bus gerilimi aralığı": "0 V - 36 V", "Eşik gerilimi": "90 V"}),
            part("U3", "ic", "5V0", "3V3"), part("Q1", "discrete", "28V_S", "G", "X"),
            {**part("R2", "passive", "IN_1", "IN_S"), "value": "330R"},
            part("U4", "ic", "IN_S", "SCK", datasheet_specs={"Giriş eşiği": "3.5 V"})],
        "test_knowledge": {"power_tree_code": [
            {"rail": "5V0", "source": "U1", "input_rail": "28V_IN", "source_kind": "regülatör"},
            {"rail": "3V3", "source": "U3", "input_rail": "5V0", "source_kind": "regülatör"}]}})


def test_board_level_limits(tmp_path):
    facts = BoardFacts(make(tmp_path))
    lim = Limits(facts)
    assert lim.withstand_problems("The board shall withstand -40 V to +80 V on 28V_IN.") == [
        "28V_IN: U1 has no reverse voltage rating", "28V_IN: U2 allows only up to 36 V", "28V_IN: U2 has no reverse voltage rating"]
    assert not lim.withstand_problems("The board shall withstand 30 V on 28V_IN.")
    assert "Q1" in lim.flags("The board shall withstand 30 V on 28V_IN.", ["28V_IN"])[0]
    assert "R2 330 Ω" in lim.flags("The low level input voltage of IN_1 shall be 3.5 V.", ["U4"])[0]
    assert not lim.flags("The low level input voltage of IN_1 shall be TBD V.", ["U4"])
    load = "The board shall provide 5V0 as 5 V over the max load of 5 A"
    assert "3V3 dönüştürücüsünü" in lim.flags(load + ".", ["U1"])[0]
    assert not lim.flags(load + ", including the current drawn by the 3V3 converter.", ["U1"])
    assert "LED" in lim.flags("The LED shall blink during activity.", ["U4"])[0]
    assert lim.capacity("U1") == "5 A" and not lim.states_load("The input current shall not exceed 5 A.")
    rails = {r["net"]: r for r in facts.rail_facts()}
    assert rails["3V3"]["role"] == "internal" and rails["3V3"]["reference_pins"] == ["J2.1"] and rails["5V0"]["role"] == "board_output"
    assert lim.uncovered([Requirement("A", "The board shall read IN_1 and 5V0 from 28V_IN.")]) == {"J1": ["SCK"], "J2": ["3V3", "JTAG_TCK"]}


def test_near_duplicates_and_rounding():
    q = [Requirement("A", t) for t in ("The board shall provide one bus interface (BUS_P, BUS_N) on J2.", "The board shall drive BUS_P and BUS_N on J2.",
                                       "The board shall provide one redundant bus interface (BUS_P, BUS_N) routed to J2.")]
    assert near_duplicates(q) == [(0, 2)] and fmt(33.125, "V") == "33.125 V"


def test_reference_documents_come_from_requirements(tmp_path):
    outline = build_outline(make(tmp_path))
    reqs = [Requirement("Mechanical Interface Requirements", "The board shall comply with MIL-STD-1553B and IEEE 802.3ab."),
            Requirement("Mechanical Interface Requirements", "The board shall provide a USB 2.0 port.")]
    items = {i.caption: i.table for i in build_document("S", outline, reqs).items if i.table}
    assert items["Military Specification and Standards"][1:] == [["MIL-STD-1553B", "TBD", "BRS-001"]]
    assert items["Industry Specifications and Standards"][1:] == [["IEEE 802.3ab", "TBD", "BRS-001"], ["USB 2.0", "TBD", "BRS-002"]]
