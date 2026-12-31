import json
from io import BytesIO

from openpyxl import load_workbook
from test_writer import FakeClient, part, power_doc  # noqa: F401

from kartai_brs.board import Board
from kartai_brs.brs_html import BrsDocument, BrsItem, parse_brs
from kartai_brs.checks import CheckRule, CheckSheet
from kartai_brs.export import review_bytes
from kartai_brs.llm.client import LLMError
from kartai_brs.outline import build_outline
from kartai_brs.requirements import Requirement
from kartai_brs.reviewer import Reviewer, document_from_requirements

SHEET = CheckSheet([
    CheckRule("Power Generation", "The block shall provide [OUT] as [V ± TOL].", "Block shall generate power.", 2, check="* Tolerans belirtilmemiş",
              design="* Akım ve gerilim tasarımla uyumlu mu", method="Test_Board"),
    CheckRule("ORING", "The board shall select the higher input.", "", 3, guidance="Çift giriş varsa"),
    CheckRule("Inrush", "The inrush current shall not exceed 17 A.", "", 4, guidance="Güç girişi varsa")])
TEXTS = ["The Power Generation Block shall provide 5V0 as 6 V.", "The board shall drive CAN_IO adequately on J1.", "The board shall blink."]


def doc(*texts):
    return BrsDocument([BrsItem(t, f"A-{n}", "3.2 Power Generation") for n, t in enumerate(texts, 1)], ["3.2 Power Generation"], columns={"id"})


def answers(system, payload):
    if "assign to every requirement" in system:
        return {"items": [{"id": r["id"], "rules": ["R2"] if "5V0" in r["text"] else []} for r in payload["requirements"]]}
    if "check each requirement" in system:
        return {"items": [{"id": r["id"], "findings": [{"rule": "R2", "severity": "error", "problem": "Tolerans yok."}] if r["rules"] else [],
                           "suggestion": "The Power Generation Block shall provide 5V0 as 6 V ± TBD." if r["rules"] else ""} for r in payload["requirements"]]}
    if "compare each requirement" in system:
        return {"items": [{"id": r["id"], "status": "mismatch", "basis": ["U1"], "reason": "Kart 5 V üretiyor, madde 6 V diyor."} if "5V0" in r["text"]
                          else {"id": r["id"], "status": "not_verifiable", "basis": [], "reason": "Veri yok."} for r in payload["requirements"]]}
    return {"rules": [{"id": r["id"], "applies": "yes" if r["id"] == "R4" else "no", "reason": "VIN konnektörden giriyor",
                       "targets": [{"subject": "VIN", "refs": ["VIN"]}] if r["id"] == "R4" else []} for r in payload["rules"]]}


class Client(FakeClient):
    def __init__(self, change=lambda s, p, a: a):
        super().__init__()
        self.change, self.seen = change, []

    def chat(self, messages):
        from test_writer import result
        system, payload = messages[0]["content"], json.loads(messages[1]["content"])
        self.seen.append((system, payload, messages))
        a = self.change(system, payload, answers(system, payload))
        if isinstance(a, Exception):
            raise a
        return result(json.dumps(a, ensure_ascii=False))


def test_code_checks_without_model():
    d = parse_brs("""<h2>3.2 X</h2><p>[A-1] The board shall start within [t] ms.</p><p>[A-1] The board shall respond adequately.</p>
      <p>[A-3] The board shall start within TBD ms.</p><p>[A-4] The board shall respond adequately.</p>""")
    r = Reviewer(d, None, None, None, None).run(model=False)
    p = [[f.problem for f in x.findings] for x in r.items]
    assert p[0] == ["Yer tutucu kalmış: [t]", "Madde numarası 2 kez kullanılmış."]
    assert "Belirsiz ifade: adequately" in p[1] and p[2] == ["TBD kalmış, değer tamamlanmalı."] and p[3][0] == "A-1 ile aynı metin."
    assert not any(x.checked for x in r.items)


def test_review_with_board(tmp_path, power_doc):  # noqa: F811
    client = Client()
    board = Board(tmp_path / "b.json", power_doc)
    r = Reviewer(doc(*TEXTS), SHEET, board, {}, client, cache_dir=tmp_path / "c", sleep=lambda _s: None).run()
    first = r.items[0]
    assert first.severity == "error" and first.design == "mismatch" and first.suggestion.endswith("6 V ± TBD.")
    assert [(f.kind, f.rule) for f in first.findings] == [("Kural", "R2"), ("Tasarım", "R2"), ("Tasarım", "")]        # 6 V kartta yok
    assert "Belirsiz ifade: adequately" in [f.problem for f in r.items[1].findings] and r.items[2].design == "not_verifiable"
    missing = [f for f in r.document if "Eksik gereksinim" in f.problem]
    assert [f.rule for f in missing] == ["R4"] and any("hiçbir maddede geçmeyen" in f.problem for f in r.document)
    design = next(p for s, p, _m in client.seen if "compare each" in s)
    assert design["requirements"][0]["design_checks"][0]["rule"] == "R2" and "U1" in {p["ref"] for p in design["board_data"]["parts"]}
    book = load_workbook(BytesIO(review_bytes(r, "kart.html")))
    rows = list(book["Maddeler"].iter_rows(min_row=2, values_only=True))
    assert rows[0][:7] == ("A-1", "3.2 Power Generation", TEXTS[0], "Hata", "Kural, Tasarım", rows[0][5], "2") and rows[0][9].endswith("TBD.") and rows[0][10] == "2"
    assert len(rows) == len(TEXTS) and rows[0][5].startswith("1) Hata: Tolerans yok.\n2) Hata: ")          # madde başına tek satır
    assert book.sheetnames == ["Maddeler", "Belge", "Özet"]


def test_requirement_check_only_and_invented_suggestion(tmp_path, power_doc):  # noqa: F811
    def change(system, payload, a):
        if "check each requirement" in system:
            a["items"][0]["suggestion"] = "The Power Generation Block shall provide 5V0 as 6 V ± 3 %."
        return a
    client = Client(change)
    r = Reviewer(doc(*TEXTS), SHEET, Board(tmp_path / "b.json", power_doc), {}, client, design=False, sleep=lambda _s: None).run()
    assert not any("compare each" in s or "decide which" in s for s, _p, _m in client.seen)
    asked = [m for s, _p, m in client.seen if "check each" in s]
    assert len(asked) == 4 and "suggestion adds 3 %" in asked[1][-1]["content"]
    assert any("Öneride dayanağı olmayan değer" in f.problem for f in r.items[0].findings)


def test_failed_job_is_reported_and_missing_search_skipped(tmp_path, power_doc):  # noqa: F811
    client = Client(lambda s, p, a: LLMError("Zaman aşımı") if "check each" in s else a)
    r = Reviewer(doc(*TEXTS), SHEET, Board(tmp_path / "b.json", power_doc), {}, client, sleep=lambda _s: None).run()
    assert r.failures and not any(x.checked for x in r.items) and "eksik gereksinim araması yapılmadı" in r.notes[0]


def test_document_from_application(tmp_path, power_doc):  # noqa: F811
    outline = build_outline(Board(tmp_path / "b.json", power_doc))
    d = document_from_requirements(outline, [Requirement("Power Generation", "The board shall x."), Requirement("Purpose", "p", kind="Information"),
                                             Requirement("Power Generation", "No.", status="rejected")])
    assert [(i.id, i.section, i.text) for i in d.items] == [("BRS-001", "3.2 Power Generation", "The board shall x.")]


def test_up_to_five_rules_and_small_window_splits_batch(tmp_path):
    sheet = CheckSheet([CheckRule(f"T{n}", f"The board shall do {n}.", "", n, check="kontrol " * 150) for n in range(2, 9)])

    def change(system, payload, a):
        if "assign to every requirement" in system:
            a["items"] = [{"id": r["id"], "rules": [f"R{n}" for n in range(2, 9)]} for r in payload["requirements"]]
        return a
    client = Client(change)
    client.model.context_window, client.model.max_output_tokens = 9_000, 1_000
    r = Reviewer(doc(*TEXTS), sheet, None, None, client, sleep=lambda _s: None).run()
    assert all(x.rules == ["R2", "R3", "R4", "R5", "R6"] and x.checked for x in r.items) and not r.failures
    parts = {tuple(q["id"] for q in p["requirements"]) for s, p, _m in client.seen if "check each" in s}
    assert sorted(i for ids in parts for i in ids) == ["M1", "M2", "M3"] and len(parts) > 1


def test_datasheets_are_used_without_a_net_name_and_for_missing_rules(tmp_path, power_doc):  # noqa: F811
    can = next(c for c in power_doc["components"] if c["refdes"] == "U4")
    can["datasheet_specs"] = {"Veri hızı": "5 Mbit/s"}
    sheet = CheckSheet([CheckRule("CAN", "The board shall support CAN at [RATE].", "", 2, design="* Hız entegreyle uyumlu mu", interface="CAN"),
                        CheckRule("CAN", "The board shall release the bus after a timeout.", "", 3, interface="CAN")])

    def change(system, payload, a):
        if "assign to every requirement" in system:
            return {"items": [{"id": "M1", "rules": ["R2"]}]}
        if "check each requirement" in system:
            return {"items": [{"id": "M1", "findings": [], "suggestion": ""}]}
        if "compare each" in system:
            return {"items": [{"id": "M1", "status": "compliant", "basis": ["U4"], "reason": "Uyuyor."}]}
        yes = "U4" in payload.get("datasheets", {})
        return {"rules": [{"id": r["id"], "applies": "yes" if yes else "no", "reason": "x",
                           "targets": [{"subject": "CAN", "refs": ["U4"]}] if yes else []} for r in payload["rules"]]}
    client = Client(change)
    d = BrsDocument([BrsItem("The board shall support bit rates up to 5 Mbit/s.", "A-1", "9 Diğer")], ["9 Diğer"], columns={"id"})
    r = Reviewer(d, sheet, Board(tmp_path / "b.json", power_doc), {}, client, sleep=lambda _s: None).run()
    data = next(p for s, p, _m in client.seen if "compare each" in s)["board_data"]
    assert next(p for p in data["parts"] if p["ref"] == "U4")["specs"]["Veri hızı"] == "5 Mbit/s"
    assert r.items[0].design == "compliant" and [f.rule for f in r.document if "Eksik gereksinim" in f.problem] == ["R3"]


def test_ground_nets_reach_the_model(tmp_path, power_doc):  # noqa: F811
    """Şasi toprağı hattı netlistte varken modele "yok" gibi görünmemeli."""
    power_doc["verified_rails"].append({"net": "CHASSIS_GND", "type": "ground", "nominal_voltage": 0})
    power_doc["components"] += [part("J9", "connector", ["CHASSIS_GND"], description="PWR_CONN_A"), part("C9", "passive", ["CHASSIS_GND", "GND"], value="10nF")]
    client = Client()
    d = doc("The board shall connect the chassis (CHASSIS_GND) to PWR_CONN_A.")
    r = Reviewer(d, SHEET, Board(tmp_path / "b.json", power_doc), {}, client, sleep=lambda _s: None).run()
    seen = {k: p for s, p, _m in client.seen for k in ("check each", "compare each") if k in s}
    assert seen["check each"]["signals"]["CHASSIS_GND"]["connector_pins"] == ["J9.1"]
    assert seen["compare each"]["board_data"]["grounds"]["CHASSIS_GND"]["links_to_other_grounds"] == ["C9 10nF -> GND"]
    assert not any("bulunamadı" in f.problem for f in r.items[0].findings)
    assert any("CHASSIS_GND" in p.get("grounds", {}) for s, p, _m in client.seen if "decide which" in s)        # yazım kuralları da görür
