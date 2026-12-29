import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from openpyxl import Workbook

from kartai_brs.board import Board, BoardError, load_board, scan_datasheets
from kartai_brs.config import AppConfig, ModelConfig, load_config, save_config
from kartai_brs.examples import ExampleSheetError, read_examples
from kartai_brs.llm.client import LLMClient
from kartai_brs.outline import build_outline, merge_sections, move_section, renumber
from kartai_brs.requirements import interface_requirements


def book(path, rows, first_sheet=None):
    wb = Workbook()
    ws = wb.active
    for r in first_sheet or rows:
        ws.append(r)
    if first_sheet:
        ws = wb.create_sheet()
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


def test_examples_headers_and_merged_section(tmp_path):
    p = book(tmp_path / "a.xlsx", [["BRS örnekleri"], ["KÖTÜ ÖRNEK", "BÖLÜM", "İYİ ÖRNEK"],
                                   ["bad 1", "2.2 Power", "good 1"], ["bad 2", None, None], [None, None, None],
                                   [None, "Genel", "good 3"]], first_sheet=[["not"]])
    s = read_examples(p)
    assert [(e.section, e.good, e.bad, e.row) for e in s.examples] == [
        ("2.2 Power", "good 1", "bad 1", 3), ("2.2 Power", "", "bad 2", 4), ("Genel", "good 3", "", 6)]
    assert s.sections == ["2.2 Power", "Genel"] and s.warnings == ["Bölümü boş satırlar üstteki bölüme sayıldı: 4."]


@pytest.mark.parametrize("rows", [[["a", "b"]], [["Bölüm", "İyi Örnek", "Kötü Örnek"]]])
def test_examples_errors(tmp_path, rows):
    with pytest.raises(ExampleSheetError):
        read_examples(book(tmp_path / "a.xlsx", rows))
    (tmp_path / "bozuk.xlsx").write_text("x")
    with pytest.raises(ExampleSheetError):
        read_examples(tmp_path / "bozuk.xlsx")


def test_load_board_rejects_netlist(tmp_path, board_doc):
    p = tmp_path / "b.json"
    p.write_text(json.dumps(board_doc), encoding="utf-8")
    b = load_board(p)
    assert b.name == "SYNBOARD" and [c["refdes"] for c in b.connectors] == ["J2", "J10"]   # DNP J3 yok
    p.write_text(json.dumps({"components": [], "nets": []}))
    with pytest.raises(BoardError, match="netlist"):
        load_board(p)


def test_scan_datasheets(tmp_path, board_doc):
    d = tmp_path / "ds"
    (d / "alt").mkdir(parents=True)
    (d / "x.json").write_text(json.dumps({"1. TEMEL BİLGİLER": {"Parça numarası (MPN)": "SYN5400RGYT. Açıklama"}}), encoding="utf-8")
    (d / "alt" / "SYN-TMP1.json").write_text("{}")
    (d / "bozuk.json").write_text("{")
    s = scan_datasheets(d, Board(tmp_path / "b.json", board_doc))
    assert set(s.matched) == {"SYN5400RGYT-TR", "SYN-TMP1"} and not s.missing and len(s.errors) == 1 and s.files == 2 and not s.review


def test_outline_numbers_and_edits(tmp_path, board_doc):
    o = build_outline(Board(tmp_path / "b.json", board_doc))
    func = [(s.number, s.title) for s in o if s.functional]
    assert func == [("3.2", "Power Generation"), ("3.3", "CAN Interface"), ("3.-", "Gösterge LED'leri"),
                    ("3.4", "Temperature Sensor")]
    assert "başarısız" in next(s for s in o if s.title == "CAN Interface").note
    i = next(i for i, s in enumerate(o) if s.functional)
    assert move_section(o, i, -1) == i                       # 3.1 sabit
    assert move_section(o, i, 1) == i + 1 and o[i].title == "CAN Interface" and o[i].number == "3.2"
    o[i].include = False
    renumber(o)
    assert o[i + 1].number == "3.2"
    m = merge_sections(o, [i + 1, i + 3, 0])
    assert m[i + 1].block_ids == ["B02", "B10"] and len(m) == len(o) - 1
    assert [s.number for s in m if s.level == 1] == [str(n) for n in range(1, 11)]


def test_interface_requirements(tmp_path, board_doc):
    r = interface_requirements(Board(tmp_path / "b.json", board_doc))
    assert len(r) == 3 and r[0].table[2][:2] == ["J10", "TBD"] and r[0].flag
    assert r[1].table == [["Pin", "Signal", "Type"], ["1", "12V_IN", "Power"], ["2", "GND", "Ground"],
                          ["3", "N$77", "Signal"], ["4", "Not connected", ""]]
    assert r[1].flag.startswith("1 pinin") and not r[2].flag and "shall" in r[1].text
    assert "olmalıdır" in interface_requirements(Board(tmp_path / "b.json", board_doc), "tr")[1].text


def test_config_roundtrip_has_no_key(tmp_path):
    cfg = AppConfig(language="tr")
    cfg.model.model_name = "m"
    assert "key" not in save_config(cfg).read_text(encoding="utf-8")
    assert load_config() == cfg
    assert AppConfig.from_dict({"language": "xx", "model": {"timeout_s": 5, "context_window": "x"}}).model.context_window == 128_000


def test_connection_sends_key_only_to_given_server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["content-length"]))
            seen.append((self.path, self.headers["authorization"]))
            body = json.dumps({"model": "m", "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = LLMClient(ModelConfig(api_url=f"http://127.0.0.1:{srv.server_port}", model_name="m"), "k").test_connection()
    finally:
        srv.shutdown()
        srv.server_close()
    assert r["ok"] and r["json_ok"] and seen == [("/v1/chat/completions", "Bearer k")]


def test_examples_guidance_and_info_columns(tmp_path):
    wb = Workbook()
    for r in (["Bölüm", "İyi Örnek", "Kötü Örnek", "Ek bilgi", "BRS Generation"],
              ["2.2 Power", "good 1", "bad 1", "bilgi", "Toleransı yaz"], [None, "good 2", None, None, None],
              ["3.1", None, None, None, "Yalnız talimat"]):
        wb.active.append(r)
    wb.active.merge_cells("A2:A3")
    wb.active.merge_cells("E2:E3")
    wb.save(tmp_path / "a.xlsx")
    s = read_examples(tmp_path / "a.xlsx")
    assert [(e.section, e.good, e.info, e.guidance) for e in s.examples] == [
        ("2.2 Power", "good 1", "bilgi", "Toleransı yaz"), ("2.2 Power", "good 2", "", "Toleransı yaz"),
        ("3.1", "", "", "Yalnız talimat")]


def test_examples_dash_is_empty_and_identical_pair_is_reported(tmp_path):
    s = read_examples(book(tmp_path / "a.xlsx", [["Bölüm", "İyi Örnek", "Kötü Örnek", "BRS Generation"],
                                                 ["A", "-", "bad", "kural"], ["A", "Good  one", "good one", "–"]]))
    assert [(e.good, e.bad, e.guidance) for e in s.examples] == [("", "bad", "kural"), ("Good  one", "good one", "")]
    assert s.warnings == ["İyi ve kötü örneği aynı olan satırlar: 3."]


def test_examples_interface_column(tmp_path):
    s = read_examples(book(tmp_path / "a.xlsx", [
        ["Arayüz", "Bölüm", "Kötü Örnek", "İyi Örnek", "Ek Bilgi", "BRS Generation"],
        ["Power", "Power Generation", "bad 1", "good 1", None, "* kural"], [None, None, "bad 2", "good 2"],
        ["Power", "-", "bad 3", "-"], ["M1553", "Architecture/\nRedundancy", "", "good 3"], [None, "Genel", None, "good 4"]]))
    assert [(e.interface, e.section, e.good, e.bad, e.guidance) for e in s.examples] == [
        ("Power", "Power Generation", "good 1", "bad 1", "* kural"), ("Power", "Power Generation", "good 2", "bad 2", ""),
        ("Power", "Power", "", "bad 3", ""), ("M1553", "Architecture/ Redundancy", "good 3", "", ""), ("", "Genel", "good 4", "", "")]
    assert [e.topic for e in s.examples] == ["Power / Power Generation", "Power / Power Generation", "Power",
                                           "M1553 / Architecture/ Redundancy", "Genel"]
