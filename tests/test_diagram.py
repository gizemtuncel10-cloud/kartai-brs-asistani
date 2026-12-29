import random
from io import BytesIO

import docx
from openpyxl import load_workbook
from PySide6.QtWidgets import QApplication
from test_writer import power_doc  # noqa: F401

from kartai_brs.board import Board
from kartai_brs.diagram import Diagram, Edge, Node, _place, build_diagram, interface_name, layout, render_png
from kartai_brs.export import Figure, build_document, excel_bytes, word_bytes
from kartai_brs.outline import build_outline


def test_links_follow_netlist(tmp_path, power_doc):  # noqa: F811
    def part(ref, cat, *nets):
        return {"refdes": ref, "category": cat, "populated": True, "pins": [{"pin": str(i), "net": n} for i, n in enumerate(nets, 1)]}
    power_doc["blocks"].append({"block_id": "B03", "name": "Processor", "kind": "functional", "components": ["U8"]})
    power_doc["components"] += [part("J7", "connector", "SPI_CLK_C", "CTRL"), {**part("R50", "passive", "SPI_CLK_C", "SPI_CLK"), "value": "33"},
                                part("U8", "ic", "SPI_CLK", "CTRL_IC", "GND", "1V8"),
                                {**part("R51", "passive", "CTRL", "CTRL_IC"), "value": "10k"}]
    board = Board(tmp_path / "b.json", power_doc)
    outline = build_outline(board)
    d = build_diagram(board, outline)
    assert {n.id for n in d.nodes} == {"J1", "J7", "Power Generation", "CAN Interface", "Processor"}
    edges = {(e.a, e.b): e for e in d.edges if not e.power}
    assert edges[("J7", "Processor")].label == "SPI"               # 33 Ω'dan geçilir, 10k'dan geçilmez
    power = {(e.a, e.b) for e in d.edges if e.power}
    assert ("J1", "Power Generation") in power
    assert not any("Processor" in p for p in power)                # iç ray çizilmez
    next(s for s in outline if s.title == "Processor").include = False
    assert "Processor" not in {n.id for n in build_diagram(board, outline).nodes}


def test_ethernet_and_usb_through_capacitors_and_magnetics(tmp_path):
    def part(ref, cat, *nets, **kw):
        pins = [{"pin": str(i), "net": n[0], "datasheet_name": n[1]} if isinstance(n, tuple) else {"pin": str(i), "net": n}
                for i, n in enumerate(nets, 1)]
        return {"refdes": ref, "category": cat, "populated": True, "pins": pins, **kw}
    block = lambda i, name, kind, *refs: {"block_id": i, "name": name, "kind": kind, "components": list(refs)}  # noqa: E731
    board = Board(tmp_path / "b.json", {
        "meta": {"board_name": "S"}, "verified_rails": [{"net": "GND", "type": "ground", "nominal_voltage": 0}],
        "blocks": [block("B1", "Processor", "functional", "U1"), block("B2", "Ethernet PHY", "interface", "U2", "T1"),
                   block("B3", "Amplifier", "functional", "U3"), block("B4", "Unused Interface", "interface", "U4")],
        "components": [
            part("U1", "ic", "RGMII_TXD0", "USB_DP", ("N$8", "SSTX_P"), "AMP_OUT"),
            part("U2", "ic", "RGMII_TXD0", ("N$1", "MDI0_P"), ("N$2", "MDI0_N")),
            part("T1", "discrete", "N$1", "N$2", "N$3", "N$4", type="Ethernet transformer"),
            part("J1", "connector", "N$3", "N$4"),
            part("J2", "connector", "USB_DP", "N$9", description="CONN USB TYPE-C"), part("C1", "passive", "N$8", "N$9"),
            part("U3", "ic", "AMP_IN", "AMP_OUT"), part("C2", "passive", "AMP_IN", "AMP_OUT"), part("J3", "connector", "AMP_IN"),
            part("U4", "ic", "GND")]})
    outline = build_outline(board)
    d = build_diagram(board, outline)
    assert {(e.a, e.b): e.label for e in d.edges} == {
        ("Ethernet PHY", "J1"): "Ethernet", ("Ethernet PHY", "Processor"): "RGMII", ("J2", "Processor"): "USB",
        ("Amplifier", "J3"): "AMP_IN", ("Amplifier", "Processor"): "AMP_OUT"}          # C2 geri besleme: geçilmez
    titles = {n.id: n.title for n in d.nodes}
    assert titles["Ethernet PHY"] == "Ethernet PHY" and "Unused Interface" not in titles


def test_summary_gives_direction_and_name_but_no_new_link(tmp_path, board_doc):
    doc = board_doc
    doc["components"] += [{"refdes": r, "category": c, "populated": True, "pins": [{"pin": str(i), "net": n} for i, n in enumerate(nets)]}
                          for r, c, nets in (("J5", "connector", ["TX_P", "TX_N", "LOOP"]), ("U5", "ic", ["TX_P", "TX_N", "D1"]),
                                             ("U6", "ic", ["D1", "LOOP"]))]
    doc["blocks"] = [{"block_id": "B1", "name": "RS-422 Interface", "kind": "functional", "components": ["U5"],
                      "signal_flow": "J5 → R9 → U5 -> U6. U5 → J10"},
                     {"block_id": "B2", "name": "Processor", "kind": "functional", "components": ["U6"],
                      "signal_flow": ["J5 → U6", "U6 → J5"]}]
    board = Board(tmp_path / "b.json", doc)
    d = build_diagram(board, build_outline(board))
    assert {(e.a, e.b): (e.label, e.to_b, e.to_a) for e in d.edges} == {
        ("J5", "RS-422 Interface"): ("RS-422", True, False), ("Processor", "RS-422 Interface"): ("D1", False, True),
        ("J5", "Processor"): ("LOOP", True, True)}


def test_interface_names():
    assert [interface_name(n) for n in ("USBDP", "USB1_D_N", "ETH0TXP", "MDI0_P", "TRD1_N", "METHOD", "PCIE1TX")] == [
        "USB", "USB", "Ethernet", "Ethernet", "Ethernet", "", "PCIe"]
    assert [interface_name(n) for n in ("/CAN1_H", "RS-422_TX", "I2C0_SDA", "SCANNER", "N$12")] == ["CAN", "RS-422", "I2C", "", ""]


def test_lines_never_cross_boxes_or_share_a_track():
    rnd = random.Random(3)
    for _ in range(60):
        nodes = [Node(f"J{i}", f"J{i}", "", True) for i in range(rnd.randint(0, 12))]
        nodes += [Node(f"B{i}", f"Block {i}") for i in range(rnd.randint(0, 14))]
        pairs = {tuple(rnd.sample([n.id for n in nodes], 2)) for _ in range(rnd.randint(0, 40))} if len(nodes) > 1 else set()
        d = Diagram(nodes, [Edge(a, b, "x", rnd.random() < .3) for a, b in sorted(pairs)])
        _place(d)
        at = layout(d)
        box = {b.node.id: b for b in at.boxes}
        verticals = []
        for line in at.lines:
            for end, name in ((line.points[0], line.edge.a), (line.points[-1], line.edge.b)):
                b = box[name]
                assert end[0] in (b.x, b.x + b.w) and b.y <= end[1] <= b.y + b.h
            for (x1, y1), (x2, y2) in zip(line.points, line.points[1:]):
                assert x1 == x2 or y1 == y2
                assert not any(min(x1, x2) < b.x + b.w and max(x1, x2) > b.x and min(y1, y2) < b.y + b.h and max(y1, y2) > b.y
                               for b in at.boxes)
                if x1 == x2:
                    verticals.append(x1)
        assert len(verticals) == len(set(verticals))


def test_figure_in_word_and_excel(tmp_path, power_doc):  # noqa: F811
    app = QApplication.instance() or QApplication([])  # noqa: F841
    board = Board(tmp_path / "b.json", power_doc)
    outline = build_outline(board)
    doc = build_document(board.name, outline, [], "en", Figure(*render_png(build_diagram(board, outline))))
    word = docx.Document(BytesIO(word_bytes(doc)))
    assert len(word.inline_shapes) == 1 and [s.page_width > s.page_height for s in word.sections] == [False, True, False]
    assert "SYNPWR Block Diagram" in [p.text for p in word.paragraphs]
    assert len(load_workbook(BytesIO(excel_bytes(doc)))["Diagram"]._images) == 1


def test_power_chain_fused_name_and_esd(tmp_path):
    def part(ref, cat, *nets, **kw):
        return {"refdes": ref, "category": cat, "populated": True, "pins": [{"pin": str(i), "net": n} for i, n in enumerate(nets, 1)], **kw}
    rail = lambda n, v: {"net": n, "type": "ground" if not v else "positive_supply", "nominal_voltage": v}  # noqa: E731
    board = Board(tmp_path / "b.json", {
        "meta": {"board_name": "S"}, "verified_rails": [rail("VIN", 28.0), rail("VIN_F", 28.0), rail("VP", 28.0), rail("5V0", 5.0), rail("GND", 0)],
        "blocks": [{"block_id": f"B{i}", "name": n, "kind": k, "components": c} for i, (n, k, c) in enumerate((
            ("Protection", "power", ["F1", "U1"]), ("Converter", "power", ["U2"]), ("Processor", "functional", ["U3"]),
            ("USB Port", "interface", ["U4"])), 1)],
        "components": [part("J1", "connector", "VIN", "GND"), part("F1", "discrete", "VIN", "VIN_F", type="Fuse"), part("U1", "ic", "VIN_F", "VP"),
                       part("U2", "ic", "VP", "5V0"), part("U3", "ic", "5V0", "USB_DP"), part("U4", "ic", "USB_DP", "GND", type="ESD protection"),
                       part("J2", "connector", "USB_DP", "GND")],
        "test_knowledge": {"power_tree_code": [
            {"rail": "VP", "source": "U1", "input_rail": "VIN_F", "source_kind": "koruma"},
            {"rail": "5V0", "source": "U2", "input_rail": "VP", "source_kind": "regülatör"}]}})
    d = build_diagram(board, build_outline(board))
    assert {(e.a, e.b): e.label for e in d.edges if e.power} == {("J1", "Protection"): "VIN", ("Protection", "Converter"): "VP"}
    assert {(e.a, e.b) for e in d.edges if not e.power} == {("J2", "USB Port"), ("Processor", "USB Port")}


def test_logic_side_of_transceiver_is_not_named_as_the_bus(tmp_path):
    def part(ref, cat, *nets):
        return {"refdes": ref, "category": cat, "populated": True, "pins": [{"pin": str(i), "net": n} for i, n in enumerate(nets, 1)]}
    board = Board(tmp_path / "b.json", {
        "meta": {"board_name": "S"}, "verified_rails": [],
        "blocks": [{"block_id": "B1", "name": "RS-422 Transmitter", "kind": "functional", "components": ["U1"]}],
        "components": [part("J1", "connector", "TX_1", "TX_2", "DRV_EN"), part("J2", "connector", "TX1_P", "TX1_N"),
                       part("U1", "ic", "TX_1", "TX_2", "DRV_EN", "TX1_P", "TX1_N")]})
    d = build_diagram(board, build_outline(board))
    assert {e.a: e.label for e in d.edges} == {"J1": "3 signals", "J2": "RS-422"}
