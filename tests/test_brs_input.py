import pytest
from openpyxl import Workbook

from kartai_brs.brs_html import BrsFileError, parse_brs, read_brs
from kartai_brs.checks import read_checks
from kartai_brs.examples import ExampleSheetError, read_examples

HEAD = ["Sınıflandırma", "Kötü Örnek", "İyi Örnek", "BRS Check Requirement", "BRS Check Design", "BRS Generation", "Doğrulama Yöntemi",
        "Verification Criteria"]


def sheet(tmp_path, *rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    wb.save(tmp_path / "k.xlsx")
    return tmp_path / "k.xlsx"


def test_check_sheet_columns(tmp_path):
    p = sheet(tmp_path, HEAD, ["Power Generation", "bad", "good", "* tolerans", "* akım", "* üret", "Test_Board", "** ölçüt"], [None, "-", "good 2"])
    a, b = read_checks(p).rules
    assert (a.section, a.good, a.bad, a.check, a.design, a.guidance, a.method, a.criteria, a.row) == (
        "Power Generation", "good", "bad", "* tolerans", "* akım", "* üret", "Test_Board", "** ölçüt", 2)
    assert (b.section, b.good, b.bad, b.check) == ("Power Generation", "good 2", "", "")
    assert [e.section for e in read_examples(p).examples] == ["Power Generation"] * 2                # yazımda da kullanılabilir
    assert "yalnız iyi" in read_checks(sheet(tmp_path, ["Bölüm", "İyi Örnek"], ["A", "g"])).warnings[0]
    with pytest.raises(ExampleSheetError):
        read_checks(sheet(tmp_path, ["a", "b"]))


def test_html_table_with_template_columns():
    d = parse_brs("""<html><title>x shall y</title><table><tr><th>ReqID</th><th>DOC-NAME</th><th>ExportType</th><th>VerMethodLevel</th>
      <th>AccTestCriteria</th><th>Notes</th></tr>
      <tr><td></td><td>3.2 Power Generation</td><td>Heading</td><td></td><td></td></tr>
      <tr><td>BRS_12</td><td>The board shall provide&nbsp;<b>5V0</b><br>as 5 V.</td><td>Requirement</td><td>Test_Board</td><td>Ölç</td></tr>
      <tr><td>BRS_13</td><td>The board uses 3 V.</td><td>Requirement</td><td></td><td></td></tr>
      <tr><td>BRS_14</td><td>Long introductory information text.</td><td>Information</td><td></td><td></td></tr></table>""")
    assert [(i.id, i.text, i.section) for i in d.items] == [
        ("BRS_12", "The board shall provide 5V0 as 5 V.", "3.2 Power Generation"), ("BRS_13", "The board uses 3 V.", "3.2 Power Generation")]
    assert d.items[0].fields == {"method": "Test_Board", "criteria": "Ölç"} and d.columns == {"id", "method", "criteria"} and d.lang == "en"


def test_html_paragraphs_nested_tables_and_matrix():
    d = parse_brs("""<p>3.2 Power 7</p><h2>3.2 Power</h2><p>[BRS-001] The board shall start.</p><p>BRS-002</p><p>It shall stop.</p>
      <table><tr><td><table><tr><td>BRS-003</td><td>The board shall blink.</td></tr></table></td></tr></table>
      <table><tr><th>Pin</th><th>Signal</th></tr><tr><td>1</td><td>GND</td></tr></table>
      <table><tr><th>Requirement</th><th>Verification Method</th></tr><tr><td>BRS-002</td><td>Analysis</td></tr></table>
      <p>3.3 CAN</p><p>MB_CAN-4: Kart CAN hattını sürmelidir.</p>""")
    assert [(i.id, i.text) for i in d.items] == [("BRS-001", "The board shall start."), ("BRS-002", "It shall stop."), ("BRS-003", "The board shall blink."),
                                                 ("MB_CAN-4", "Kart CAN hattını sürmelidir.")]
    assert d.sections == ["3.2 Power", "3.3 CAN"] and d.items[1].fields == {"method": "Analysis"}


def test_rowspan_and_encoding(tmp_path):
    p = tmp_path / "b.htm"
    p.write_bytes("""<meta charset=windows-1254><table><tr><th>Bölüm</th><th>Madde No</th><th>Gereksinim</th></tr>
      <tr><td rowspan=2>Güç</td><td>A-1</td><td>Kart çalışmalıdır.</td></tr><tr><td>A-2</td><td>Kart durmalıdır.</td></tr></table>""".encode("cp1254"))
    d = read_brs(p)
    assert [(i.id, i.text) for i in d.items] == [("A-1", "Kart çalışmalıdır."), ("A-2", "Kart durmalıdır.")] and d.lang == "tr"
    p.write_text("<p>boş</p>")
    with pytest.raises(BrsFileError, match="bulunamadı"):
        read_brs(p)


def test_single_sheet_serves_writing_and_review(tmp_path):
    p = sheet(tmp_path, ["Arayüz", "Sınıflandırma", "Kötü Örnek", "İyi Örnek", "Ek Bilgi", "BRS Generation", "BRS Check Requirement",
                         "BRS Check Design", "Doğrulama Yöntemi", "Verification Notes"],
              ["Discrete", "Discrete Input", "bad", "good", "koşul", "üret", "yazım", "tasarım", "Test_Board", "ölçüt"])
    e, r = read_examples(p).examples[0], read_checks(p).rules[0]
    assert (e.interface, e.section, e.good, e.bad, e.info, e.guidance) == ("Discrete", "Discrete Input", "good", "bad", "koşul", "üret")
    assert (r.topic, r.info, r.guidance, r.check, r.design, r.method, r.criteria) == (
        "Discrete / Discrete Input", "koşul", "üret", "yazım", "tasarım", "Test_Board", "ölçüt")
