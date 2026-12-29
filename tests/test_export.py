from datetime import datetime
from io import BytesIO

import docx
import pytest
from openpyxl import load_workbook

from kartai_brs.board import Board
from kartai_brs.export import COLUMNS, build_document, excel_bytes, export, word_bytes
from kartai_brs.outline import build_outline
from kartai_brs.requirements import APPROVED, REJECTED, Requirement, interface_requirements


@pytest.fixture
def parts(tmp_path, board_doc):
    board = Board(tmp_path / "b.json", board_doc)
    reqs = interface_requirements(board)
    reqs += [Requirement("Power Generation", "The board shall generate 3.3 V ± TBD.", basis="U1", flag="TBD değeri tamamlayın", rule="R7"),
             Requirement("Power Generation", "Removed shall.", status=REJECTED),
             Requirement("CAN Interface", "=The\x01 board shall provide CAN.", basis="J10.1", flag="bak", status=APPROVED),
             Requirement("Gösterge LED'leri", "Excluded section shall."),
             Requirement("Purpose", "Purpose text.", kind="Information")]
    return build_outline(board), reqs


def test_document_numbers_and_empty_sections(parts):
    doc = build_document("SYNBOARD", *parts)
    assert [(i.req_id, i.text[:9]) for i in doc.requirements][-2:] == [("BRS-004", "The board"), ("BRS-006", "=The\x01 boa")]
    texts = [i.text for i in doc.items]
    assert "Removed shall." not in texts and [r.text for r in doc.unplaced] == ["Excluded section shall."]
    assert texts[texts.index("1.2 Scope") + 1] == "TBD" and texts[texts.index("1.3 Reference Documents") + 1].startswith("1.3.1")
    assert [r[0] for r in doc.items[-1].table[1:]] == [i.req_id for i in doc.requirements]


def test_excel(parts):
    book = load_workbook(BytesIO(excel_bytes(build_document("SYNBOARD", *parts))))
    rows = [dict(zip(COLUMNS, r)) for r in book["BRS"].iter_rows(min_row=2, values_only=True)]
    assert [c.value for c in book["BRS"][1]] == COLUMNS and len(COLUMNS) == 17
    by_id = {r["ReqID"]: r for r in rows if r["ReqID"]}
    assert by_id["BRS-004"]["Notes"] == "U1\nKural: Excel 7. satır\nKontrol: TBD değeri tamamlayın"
    assert (by_id["BRS-004"]["Status"], by_id["BRS-004"]["Safety"], by_id["BRS-004"]["ExportType"]) == ("Draft", "TBD", "Requirement")
    can = by_id["BRS-006"]
    assert can["Text"] == "=The board shall provide CAN." and can["Status"] == "Approved" and can["Notes"] == "J10.1"
    assert all(c.data_type != "f" for row in book["BRS"].iter_rows() for c in row)
    ref = by_id["BRS-003"]["Notes"].rpartition("!A")[2]                        # J10'un pin tablosu
    ws = book["Tables"]
    assert ws.cell(int(ref), 1).value == "J10 Connector Pinout" and ws.cell(int(ref) + 2, 2).value == "CAN_H"


@pytest.mark.parametrize("lang,mark", [("en", "(Draft)"), ("tr", "(Taslak)")])
def test_word(parts, lang, mark):
    word = docx.Document(BytesIO(word_bytes(build_document("SYNBOARD", *parts, lang))))
    heads = [p.text for p in word.paragraphs if p.style.name.startswith("Heading")]
    assert heads[0] == "1 INTRODUCTION" and "3.2 Power Generation" in heads and not any("LED" in h for h in heads)
    text = [p.text for p in word.paragraphs]
    assert f"[BRS-004] The board shall generate 3.3 V ± TBD. {mark}" in text and "[BRS-006] =The board shall provide CAN." in text
    assert len(word.tables) == 4 and word.tables[1].cell(1, 1).text == "12V_IN"
    assert not any("Kontrol" in t for t in text)


def test_export_never_overwrites(parts, tmp_path):
    doc = build_document("SYN/BOARD:1", *parts)
    now = datetime(2026, 1, 2, 3, 4)
    first = export(doc, tmp_path, True, True, now)
    assert [p.name for p in first] == ["SYN_BOARD_1_BRS_2026-01-02_0304.xlsx", "SYN_BOARD_1_BRS_2026-01-02_0304.docx"]
    assert [p.name for p in export(doc, tmp_path, True, False, now)] == ["SYN_BOARD_1_BRS_2026-01-02_0304_2.xlsx"]
    with pytest.raises(FileNotFoundError, match="klasörü"):
        export(doc, tmp_path / "yok", True, True)
