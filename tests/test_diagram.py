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


def test_interface_names():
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
