import json

import pytest

from kartai_brs.board import Board
from kartai_brs.config import ModelConfig
from kartai_brs.examples import Example, ExampleSheet
from kartai_brs.facts import BoardFacts
from kartai_brs.llm.client import ChatResult, LLMError
from kartai_brs.llm.json_call import ask_json, trim_repetition
from kartai_brs.outline import build_outline
from kartai_brs.quantity import find_quantities, parse_ohm
from kartai_brs.writer import Writer


def part(ref, cat, nets, **kw):
    pins = [{"pin": str(i), "net": n} if isinstance(n, str) else {"pin": str(i), "net": n[1], "datasheet_name": n[0]}
            for i, n in enumerate(nets, 1)]
    return {"refdes": ref, "category": cat, "mpn": f"SYN-{ref}", "populated": True, "pins": pins, **kw}


@pytest.fixture
def power_doc():
    rail = lambda n, v, t="positive_supply": {"net": n, "type": t, "nominal_voltage": v}  # noqa: E731
    return {
        "meta": {"board_name": "SYNPWR"},
        "verified_rails": [rail("VIN", 24.0), rail("VIN_F", 24.0), rail("5V0", 5.0), rail("1V8", 1.8), rail("GND", 0, "ground")],
        "blocks": [
            {"block_id": "B01", "name": "Power Generation", "kind": "power", "function": "5V0 ve 1V8", "components": ["U1", "U2", "U3", "R1", "R2", "R3", "F1"]},
            {"block_id": "B02", "name": "CAN Interface", "kind": "functional", "function": "CAN", "components": ["U4", "R9"]}],
        "components": [
            part("J1", "connector", ["VIN", "GND", "5V0", "CAN_IO"], block_id="B02"),
            part("F1", "discrete", ["VIN", "VIN_F"], type="Fuse", block_id="B01"),
            part("U1", "ic", [("IN", "VIN_F"), ("OUT", "5V0"), ("GND", "GND")], block_id="B01", type="Regulator",
                 datasheet_specs={"Çıkış akımı": "3 A", "Çıkış doğruluğu": "±2 %"},
                 regulator_analysis={"input_net": "VIN_F", "output_net": "5V0", "expected_output": 5.0}),
            part("U2", "ic", [("IN", "5V0"), ("OUT", "1V8")], block_id="B01", type="LDO", datasheet_specs={"Çıkış akımı": "500 mA"}),
            part("U3", "ic", [("UV", "UV_NODE"), ("SNS", "VIN_F"), ("OUT", "VOUT")], block_id="B01", type="Surge stopper",
                 datasheet_specs={"UV eşik gerilimi": "1.25 V", "Akım algılama eşiği": "50 mV"}),
            part("R1", "passive", ["VIN_F", "UV_NODE"], value="90k"), part("R2", "passive", ["UV_NODE", "GND"], value="10k"),
            part("R3", "passive", ["VIN_F", "VOUT"], value="0.01"),
            part("U4", "ic", [("CANH", "CAN_H")], block_id="B02", type="CAN transceiver"),
            part("R9", "passive", ["CAN_H", "CAN_IO"], value="33R")],
        "test_knowledge": {
            "power_tree_code": [
                {"rail": "VIN", "source": "J1.1", "source_kind": "giriş konnektörü"},
                {"rail": "VIN_F", "source": "F1", "source_kind": "filtre/köprü", "input_rail": "VIN"},
                {"rail": "5V0", "source": "U1", "source_kind": "regülatör", "input_rail": "VIN_F"},
                {"rail": "1V8", "source": "U2", "source_kind": "regülatör", "input_rail": "5V0"}],
            "test_points": [{"refdes": "TP1", "net": "5V0", "expected_voltage": 5.0}]}}


SHEET = ExampleSheet([
    Example("Power Generation", "The block shall provide [OUT_SIGNAL] as [V_LEVEL ± TOL] over the max load of [I_LEVEL].",
            "Block shall generate power.", 2, guidance="Gerilim üreten entegre varsa yaz"),
    Example("Power Generation", "The inrush current shall not exceed 17 A peak.", "Inrush current should be low.", 3),
    Example("ORING", "The board shall select the higher input.", "", 4, guidance="Çift giriş yoksa oluşturma"),
    Example("Genel", "Use short sentences", "", 5)])

MATCH = {"R2": {"applies": "yes", "reason": "U1 ve U2", "targets": [
            {"subject": "5V0", "refs": ["U1", "5V0"], "blocks": ["B01"]}, {"subject": "1V8", "refs": ["U2", "1V8"], "blocks": ["B01"]}]},
         "R3": {"applies": "yes", "reason": "VIN konnektörden", "targets": [
            {"subject": "VIN", "refs": ["VIN"], "blocks": ["B01"], "input_power": True}]},
         "R4": {"applies": "no", "reason": "Tek giriş var", "targets": []}}
TEXTS = {"R2": [("The Power Generation Block shall provide 5V0 as 5 V ± 2 % over the max load of 3 A.", ["U1"]),
                ("The Power Generation Block shall provide 1V8 as 1.8 V ± TBD.", ["U2.2"])],
         "R3": [("The inrush current on VIN shall not exceed TBD A at 24 V.", ["VIN"])]}


class FakeClient:
    """İstekteki işi tanıyıp cevap üreten sahte model. ``hook(kind, payload)`` cevabı değiştirebilir."""

    def __init__(self, hook=lambda kind, payload: None):
        self.model = ModelConfig(api_url="https://x", model_name="m")
        self.hook, self.calls = hook, []

    def chat(self, messages):
        system, payload = messages[0]["content"], json.loads(messages[1]["content"])
        kind = ("match" if "decide which writing rules" in system else "rules" if "for the given rules" in system else "fill" if "still contain TBD" in system else
                "general" if "no\nspecific rule" in system else "document" if "introductory" in system else "acronyms")
        self.calls.append((kind, payload, messages))
        answer = self.hook(kind, payload)
        if isinstance(answer, (Exception, ChatResult)):
            if isinstance(answer, Exception):
                raise answer
            return answer
        if answer is None:
            answer = {
                "match": lambda: {"rules": [{"id": r["id"], **MATCH[r["id"]]} for r in payload["rules"]]},
                "rules": lambda: {"requirements": [{"rule": r["id"], "text": t, "basis": b, "note": "Datasheet"}
                                                   for r in payload["rules"] for t, b in TEXTS[r["id"]]]},
                "fill": lambda: {"requirements": [{"id": r["id"], "text": r["text"], "open": [{"what": "tolerans", "why": "system"}]}
                                                  for r in payload["requirements"]]},
                "general": lambda: {"requirements": [{"text": "The board shall provide a CAN interface on J1.", "basis": ["U4", "CAN_IO"]}]},
                "document": lambda: {"purpose": "P", "scope": "S", "architecture": "24 V input."},
                "acronyms": lambda: {"acronyms": [{"term": "CAN", "meaning": "Controller Area Network"}, {"term": "ZZZ", "meaning": "x"}]},
            }[kind]()
        return result(answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False))


def result(text, finish="stop", reasoning="", tokens=50):
    return ChatResult(text, finish, 1000, tokens, "m", 0.1, 3000, reasoning=reasoning)


def make(doc, client, tmp_path, **kw):
    board = Board(tmp_path / "b.json", doc)
    return Writer(board, {}, SHEET, build_outline(board), client, cache_dir=tmp_path / "c", sleep=lambda _s: None, **kw)


def test_quantities_and_ohms():
    values = lambda t: [q for q, _r, _a in find_quantities(t)]  # noqa: E731
    assert values("3V3, 7 - 25 V, 300mA") == [(3.3, "V"), (7.0, "V"), (25.0, "V"), (0.3, "A")]
    assert values("5 V ± 2 % within 10 ms") == [(5.0, "V"), (2.0, "%"), (0.01, "s")]
    assert [parse_ohm(x) for x in ("4K99", "RES,10K,1%,0402", "10mR", "100nF", "0R")] == [4990, 10000, 0.01, None, 0]


def test_facts(power_doc, tmp_path):
    f = BoardFacts(Board(tmp_path / "b.json", power_doc))
    assert f.external["CAN_H"] == ["J1.4 (R9 üzerinden)"] and "1V8" not in f.external
    roles = {r["net"]: r["role"] for r in f.rail_facts()}
    assert roles == {"VIN": "board_input", "VIN_F": "board_input", "5V0": "board_output", "1V8": "internal"}
    text = " ".join(f.computed("U3"))
    assert "VIN_F = 12.5 V (hesaplanan)" in text and "akım 5 A (hesaplanan)" in text
    assert f.exists("U1.2") and f.exists("5V0") and not f.exists("U1.9") and not f.exists("U99")


def test_run_places_flags_and_reports(power_doc, tmp_path):
    client = FakeClient()
    r = make(power_doc, client, tmp_path).run()
    by = {q.text: q for q in r.requirements}
    first = by[TEXTS["R2"][0][0]]
    assert first.section == "Power Generation" and first.rule == "R2" and first.basis.startswith("U1 —")
    assert first.flag == ("Akım datasheet kapasitesinden türetildi, onaylayın; 5V0 kartta 1V8 dönüştürücüsünü de besliyor; "
                          "akım paylaşılır")
    assert by[TEXTS["R2"][1][0]].flag == "TBD: tolerans (sistem kararı)"
    assert by[TEXTS["R3"][0][0]].section == "Power Interface Requirements"
    can = by["The board shall provide a CAN interface on J1."]
    assert can.section == "CAN Interface" and "genel kalıpla" in can.flag and not can.rule
    assert {x.rule.id: x.status for x in r.rules} == {"R2": "written", "R3": "written", "R4": "skipped"}
    assert next(x for x in r.rules if x.rule.id == "R4").reason == "Tek giriş var (İncelenen datasheet: U1, U2, U3)"
    assert [q for q in r.requirements if q.section.startswith("Acronyms")][0].table[1:] == [["CAN", "Controller Area Network"]]
    order = [q.section for q in r.requirements]
    assert order[0] == "Purpose" and order[-1] == "TESTABILITY REQUIREMENTS" and not r.failures
    write = next(p for k, p, _m in client.calls if k == "rules" and p["section"].startswith("3."))
    assert {p["ref"] for p in write["data"]["parts"]} == {"U1", "U2"}
    assert write["general_style"][0]["good_example"] == "Use short sentences"

    again = FakeClient(lambda *_a: AssertionError("sorulmamalı"))
    assert [q.text for q in make(power_doc, again, tmp_path).run().requirements] == [q.text for q in r.requirements]


def test_copied_example_value_and_placeholder_are_corrected_or_flagged(power_doc, tmp_path):
    bad = {"requirements": [{"rule": "R3", "text": "The inrush current of [INPUT] shall not exceed 17 A at 24 V on U77.", "basis": ["VIN"]}]}
    client = FakeClient(lambda k, p: bad if k == "rules" and p["rules"][0]["id"] == "R3" else None)
    r = make(power_doc, client, tmp_path).run()
    q = next(q for q in r.requirements if "17 A" in q.text)
    assert "örnekten kopyalanmış" in q.flag and "yer tutucu" in q.flag and "U77 kartta yok" in q.flag
    asked = [m for k, p, m in client.calls if k == "rules" and p["rules"][0]["id"] == "R3"]
    assert len(asked) == 4 and "copied from the example" in asked[1][-1]["content"]


def test_unknown_match_ref_is_not_used(power_doc, tmp_path):
    def hook(kind, payload):
        if kind == "match":
            return {"rules": [{"id": r["id"], "applies": "yes", "reason": "x", "targets": [{"subject": "s", "refs": ["U99"]}]}
                              for r in payload["rules"]]}
    r = make(power_doc, FakeClient(hook), tmp_path).run()
    assert {x.status for x in r.rules} == {"skipped"} and "dayanak gösteremedi" in r.rules[0].reason


def test_empty_thinking_answer_splits_the_job(power_doc, tmp_path):
    client = FakeClient(lambda k, p: result("", "length", "düşünme") if k == "match" and len(p["rules"]) > 1 else None)
    r = make(power_doc, client, tmp_path).run()
    first = [len(p["rules"]) for k, p, _m in client.calls if k == "match" and "datasheets" not in p]
    assert first == [3, 1, 2, 1, 1] and not r.failures


def test_absent_rule_is_checked_again_with_the_datasheets(power_doc, tmp_path):
    """Özetten "yok" denen kural, arayüzünün parçalarının datasheet'iyle yeniden sorulur; her arayüzde."""
    next(c for c in power_doc["components"] if c["refdes"] == "U4")["datasheet_specs"] = {"TXD zaman aşımı": "TXD 2 ms low kalırsa sürücü kapanır"}
    sheet = ExampleSheet([Example("CAN", "The board shall release the bus after a transmitter timeout.", "", 2, interface="CAN"),
                          Example("Ethernet", "The board shall support 1000BASE-T.", "", 3, interface="Ethernet")])

    def hook(kind, p):
        if kind == "match":
            found = "2 ms" in json.dumps(p.get("datasheets", ""))
            return json.dumps({"rules": [{"id": r["id"], "applies": "yes" if found and r["id"] == "R2" else "no", "reason": "x", "targets":
                               [{"subject": "CAN", "refs": ["U4"], "blocks": ["B02"]}] if found and r["id"] == "R2" else []} for r in p["rules"]]})
        if kind == "rules":
            return json.dumps({"requirements": [{"rule": "R2", "text": "The board shall release the CAN bus within 2 ms.", "basis": ["U4"], "note": "U4"}]})
    client = FakeClient(hook)
    board = Board(tmp_path / "b.json", power_doc)
    r = Writer(board, {}, sheet, build_outline(board), client, sleep=lambda _s: None).run()
    second = [p for k, p, _m in client.calls if k == "match" and "datasheets" in p]
    assert [([x["id"] for x in p["rules"]], list(p["datasheets"])) for p in second] == [(["R2"], ["U4"])]     # Ethernet parçası yok: sorulmaz
    assert any(q.rule == "R2" and "2 ms" in q.text for q in r.requirements)


def test_writing_sees_the_datasheets_of_the_other_parts(power_doc, tmp_path):
    power_doc["components"].append(part("U5", "ic", [("RXD", "CAN_H"), ("X", "OTHER")], type="MCU", datasheet_specs={"CAN hızı": "1 Mbit/s"}))
    w = make(power_doc, FakeClient(), tmp_path)
    data = w._detail(["U1"], ["B01"], {"section": "x"})
    assert {"U2", "U3"} <= set(data["related_datasheets"]) and "U1" not in data["related_datasheets"]
    assert w._detail(["U4"], ["B02"], {"section": "x"})["related_datasheets"]["U5"]["CAN hızı"] == "1 Mbit/s"


def test_failed_section_is_retried_then_reported(power_doc, tmp_path):
    logs, state = [], {"n": 0}

    def hook(kind, payload):
        if kind == "rules" and payload["rules"][0]["id"] == "R3":
            return LLMError("Zaman aşımı")
        if kind == "general" and state["n"] == 0:
            state["n"] = 1
            return LLMError("geçici")
    r = make(power_doc, FakeClient(hook), tmp_path, log=logs.append).run()
    assert len(r.failures) == 1 and "R3" in r.failures[0]
    assert {x.rule.id: x.status for x in r.rules}["R3"] == "failed"
    assert any(q.section == "CAN Interface" for q in r.requirements)
    with pytest.raises(LLMError):
        make(power_doc, FakeClient(lambda *_a: LLMError("401", status=401)), tmp_path / "x").run()


def test_cancel_keeps_finished_calls(power_doc, tmp_path):
    client = FakeClient()
    r = make(power_doc, client, tmp_path, cancelled=lambda: len(client.calls) >= 1).run()
    assert r.cancelled and len(client.calls) == 1 and len(list((tmp_path / "c").iterdir())) == 1


def test_small_window_still_fits(power_doc, tmp_path):
    client = FakeClient()
    client.model.context_window, client.model.max_output_tokens = 9_000, 2_000
    power_doc["components"][2]["datasheet_specs"] |= {f"Alan {i}": "uzun açıklama " * 20 for i in range(40)}
    w = make(power_doc, client, tmp_path)
    r = w.run()
    assert not r.failures and any("bütçesine sığmadı" in n for n in r.notes)
    assert max(len(json.dumps(p, ensure_ascii=False)) for _k, p, _m in client.calls) < 3 * 9_000


def test_cut_answer_is_continued_and_loop_trimmed():
    full = json.dumps({"a": "".join(chr(65 + i % 26) + str(i) for i in range(30)), "b": [1, 2, 3]})
    parts = [result(full[:40], "length"), result(full[30:])]
    client = type("C", (), {"model": ModelConfig(), "chat": lambda self, m: parts.pop(0)})()
    assert ask_json(client, [], lambda o: [])[0] == json.loads(full)
    unit = "".join(f'{{"n": {i}}},' for i in range(60))
    assert trim_repetition(unit * 6) == unit and trim_repetition(unit) is None


def test_single_letter_and_state_placeholders_are_caught(tmp_path, power_doc):
    w = Writer(Board(tmp_path / "b.json", power_doc), None, None, [], None)
    found = w.problems("The board shall disable 5V0 within [t] ms after CAN_IO is [active:high], bus D[0], [TBD].", set())
    assert [p for p in found if "placeholder" in p] == ["placeholder left: [t]", "placeholder left: [active:high]"]


def test_names_ranges_and_units_of_the_examples_are_caught(tmp_path, power_doc):
    power_doc["components"].append(part("J9", "connector", [f"/IO/DISC_{i}" for i in range(4)] + ["/IO/LINK_OK"]))
    sheet = ExampleSheet([Example("Rate", "XYZ-100 LS shall run at 250 kbps ± 50 ppm on KN4 with LINK_OK, SOME_SIG.", "QRST shall work.", 2,
                                  info="250 kbps örnek"), Example("D", "FPGA shall provide six (6) inputs.", "", 3)])
    w = Writer(Board(tmp_path / "b.json", power_doc), None, sheet, [], None)
    check = lambda t, pool=frozenset(): w.problems(t, set(pool))  # noqa: E731
    assert w.foreign == {"XYZ-100", "QRST", "KN4"} and w.placeholders == {"SOME_SIG"} and w.example_counts == {6}
    assert not check("The SYNPWR shall read DISC_[0:3] and LINK_OK by the FPGA.")
    assert check("The board shall read DISC_[0:5].") == ["DISC_[0:5] is not on the board"]
    assert len(check("The XYZ-100 shall send on KN4.")) == 2
    assert len(check("The board shall run at 250 kbps ± 50 ppm.")) == 2
    assert not check("The board shall run at 1 Mbps.", {(1e6, "bit/s")})
    assert check("The board shall respond within <x> ms, VOLTAGE LEVEL V.") == ["placeholder left: <x>", "placeholder left: VOLTAGE LEVEL"]
    assert check("The board shall send CLP (BÜTÜNLÜK).") == ["Turkish text in an English requirement"]


def test_data_units():
    got = [q for q, _r, _a in find_quantities("2.97 Gbit/s, 10 Mb/s, 8 GT/s, 35 RPM, 0.006°, 3.3Vp, 25°C, 12.5 kbps")]
    assert [(round(v, 6), u) for v, u in got] == [(2.97e9, "bit/s"), (1e7, "bit/s"), (8e9, "T/s"), (35, "rpm"), (0.006, "°"), (3.3, "V"),
                                                  (25, "°C"), (12500, "bit/s")]


def test_resistors_are_given_and_rest_of_ruled_section_is_asked(power_doc, tmp_path):
    power_doc["components"].append({**part("R40", "passive", ["CAN_IO", "5V0"]), "value": "4k7"})
    f = BoardFacts(Board(tmp_path / "b.json", power_doc))
    assert "R40 4.7 kΩ pull-up, 5V0" in f.resistors("CAN_IO")
    match = {"rules": [{"id": i, "applies": "yes", "reason": "x", "targets": [{"subject": "CAN", "refs": ["CAN_IO"], "blocks": ["B02"]}]}
                       for i in ("R2", "R3", "R4")]}
    rules = {"requirements": [{"rule": i, "text": f"The board shall pull CAN_IO up with 4.7 kOhm in case {i[1]}, rise time 10 % to 90 %.", "basis": ["CAN_IO"]}
                              for i in ("R2", "R3", "R4")]}
    client = FakeClient(lambda k, p: match if k == "match" else rules if k == "rules" else None)
    r = make(power_doc, client, tmp_path).run()
    assert not any("Düzeltin" in q.flag for q in r.requirements if q.rule)
    asked = next(p for k, p, _m in client.calls if k == "general" and "CAN" in p["section"])
    assert len(asked["already_written"]) == 3


def protected_input(tmp_path):
    """28 V giriş, UV/OV/akım koruması: eşikler ve sıcaklık yalnız datasheet'in farklı yerlerinde."""
    rail = lambda n, v: {"net": n, "type": "ground" if not v else "positive_supply", "nominal_voltage": v}  # noqa: E731
    r = lambda ref, a, b, v: {**part(ref, "passive", [a, b]), "value": v}  # noqa: E731
    return Board(tmp_path / "b.json", {
        "meta": {"board_name": "SYNP"}, "verified_rails": [rail("28VDC_1", 28.0), rail("28V_S", 28.0), rail("GND", 0)],
        "blocks": [{"block_id": "B01", "name": "Input Protection", "kind": "power", "function": "koruma", "components": ["U1", "R1", "R2", "R3", "R4", "R5"]}],
        "components": [part("J1", "connector", ["28VDC_1", "GND"]),
                       part("U1", "ic", [("VCC", "28VDC_1"), ("SNS", "28V_S"), ("UV", "UVN"), ("OV", "OVN"), ("GND", "GND")], block_id="B01",
                            datasheet_specs={"Supply voltage range": "4 V - 80 V", "Elektriksel": {"UV threshold": {"min": "1.22 V", "typ": "1.25 V", "max": "1.28 V"},
                                                                                                   "OV threshold": "1.25 V ± 2 %"},
                                             "Current limit threshold": "50 mV", "Turn-off delay": "5 µs", "Operating ambient temperature": "-40 °C to 85 °C"}),
                       r("R1", "28VDC_1", "UVN", "124k 1%"), r("R2", "UVN", "GND", "10k 1%"), r("R3", "28VDC_1", "OVN", "255k 1%"), r("R4", "OVN", "GND", "10k 1%"),
                       r("R5", "28VDC_1", "28V_S", "10mR 1%")]})


def test_derived_input_data(tmp_path):
    w = Writer(protected_input(tmp_path), {}, None, [], None)
    text = " ".join(w.facts.computed("U1"))
    assert "28VDC_1 = 16.75 V (hesaplanan), toleransla 16.05 V - 17.47 V" in text and "akım 5 A (hesaplanan)" in text
    lines = w.input_data["28VDC_1"]
    assert lines[0].startswith("çalışma aralığı 17.47 V - 31.84 V") and "UV eşiği" in lines[0] and "OV eşiği" in lines[0]
    assert lines[1].startswith("giriş akımı üst sınırı 5 A") and lines[2].startswith("giriş gücü üst sınırı 140 W")
    assert w.derived.temperature() == (-40, 85, [])


def test_tbd_is_filled_only_with_real_source(tmp_path):
    board = protected_input(tmp_path)
    sheet = ExampleSheet([Example("Protection", "x", "", 2)])
    first = {"requirements": [
        {"rule": "R2", "text": "The board shall accept 28VDC_1 of 28 V ± TBD at TBD °C ambient temperature.", "basis": ["28VDC_1"]},
        {"rule": "R2", "text": "The board shall disable its outputs within TBD ms when 28VDC_1 falls below TBD.", "basis": ["U1"]},
        {"rule": "R2", "text": "The inrush current on 28VDC_1 shall not exceed TBD.", "basis": ["28VDC_1"]}]}
    fills = {
        "T1": {"text": "The board shall accept 28VDC_1 between 17.47 V and 31.84 V.", "dropped": ["ortam sıcaklığı"],
               "filled": [{"value": "17.47 V", "part": "", "field": "input_data"}, {"value": "31.84 V", "part": "", "field": "input_data"}]},
        "T2": {"text": "The board shall disable its outputs within TBD ms when 28VDC_1 falls below 16.75 V ± 4.3 %.",
               "filled": [{"value": "16.75 V", "part": "U1", "field": "computed"}], "open": [{"what": "kapanma süresi", "why": "datasheet", "part": "U1"}]},
        "T3": {"text": "The inrush current on 28VDC_1 shall not exceed 12 A.", "filled": [{"value": "12 A", "part": "U1", "field": "Current limit threshold"}]}}

    def hook(kind, payload):
        if kind == "match":
            return {"rules": [{"id": "R2", "applies": "yes", "reason": "x", "targets": [{"subject": "28V", "refs": ["U1", "28VDC_1"], "blocks": ["B01"]}]}]}
        if kind == "rules":
            return first
        if kind == "fill":
            return {"requirements": [{"id": r["id"], **fills[r["id"]]} for r in payload["requirements"]]}
    client = FakeClient(hook)
    res = Writer(board, {}, sheet, build_outline(board), client, sleep=lambda _s: None).run()
    q = [x for x in res.requirements if x.rule]
    assert q[0].text == fills["T1"]["text"] and "Kaynak: 17.47 V: input_data" in q[0].basis and "çıkarılan koşul: ortam sıcaklığı" in q[0].basis
    assert "kaynağını kontrol edin" in q[0].flag and "TBD:" not in q[0].flag
    assert "16.75 V" in q[1].text and "TBD: kapanma süresi (datasheet'te bulunamadı: U1)" in q[1].flag
    assert q[2].text.endswith("shall not exceed TBD.") and res.tbd == 2                              # uydurma 12 A alınmaz
    asked = [m for k, _p, m in client.calls if k == "fill"]
    assert len(asked) == 4 and "12 A is not in the data of U1" in asked[1][-1]["content"]
    env = next(x for x in res.requirements if x.section == "ENVIRONMENTAL REQUIREMENTS")
    assert env.text == "The board shall operate over an ambient temperature range of -40 °C to +85 °C." and "onaylayın" in env.flag
    sent = next(p for k, p, _m in client.calls if k == "fill")
    assert sent["datasheets"]["U1"]["Turn-off delay"] == "5 µs"


def test_whole_datasheet_reaches_the_model(tmp_path):
    from kartai_brs.datasheets.loader import parse_datasheet
    board = protected_input(tmp_path)
    u1 = board.components[1]
    u1["datasheet_specs"] = {}
    for p in u1["pins"]:
        p.pop("datasheet_name")
    ds = parse_datasheet({"1. TEMEL BİLGİLER": {"Çalışma sıcaklığı": "-55 °C ile 125 °C"}, "3. TEKNİK ÖZELLİKLER": {"Besleme aralığı": "4 V - 80 V"},
                          "4. PİNLER VE PİN FONKSİYONLARI": [{"Pin numarası": "3", "Pin adı": "UV", "Elektriksel karakteristik": "Eşik 1.25 V"}],
                          "5. ZAMANLAMA": {"Kapanma gecikmesi": "2 ms"}}, tmp_path / "x.json")
    w = Writer(board, {u1["mpn"]: ds}, None, [], None)
    sheet = w.facts.sheet("U1")
    assert "2 ms" in " ".join(sheet.values()) and sheet["Pin 3 UV"] == "Eşik 1.25 V"
    assert "28VDC_1 = 16.75 V" in " ".join(w.facts.computed("U1")) and w.derived.temperature()[:2] == (-55, 125)


def test_redundant_input_shares_the_protection(tmp_path):
    board = protected_input(tmp_path)
    doc = board.doc
    for c in doc["components"][1:]:                                                    # koruma ORing çıkışında
        for p in c["pins"]:
            p["net"] = "28V_OR" if p["net"] == "28VDC_1" else p["net"]
    doc["verified_rails"] += [{"net": n, "type": "positive_supply", "nominal_voltage": 28.0} for n in ("28VDC_2", "28V_OR")]
    doc["components"] += [part("J2", "connector", ["28VDC_2", "GND"]), part("Q1", "discrete", ["28VDC_1", "G1", "28V_OR"]),
                          part("Q2", "discrete", ["28VDC_2", "G2", "28V_OR"])]
    data = Writer(Board(tmp_path / "b.json", doc), {}, None, [], None).input_data
    assert data["28VDC_1"] == data["28VDC_2"] and data["28VDC_2"][0].startswith("çalışma aralığı 17.47 V - 31.84 V")
