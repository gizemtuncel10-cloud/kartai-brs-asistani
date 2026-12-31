import faulthandler
import json
import sys
import time

import pytest
from openpyxl import Workbook
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication

from kartai_brs import keystore
from kartai_brs.config import AppConfig, load_config
from kartai_brs.requirements import APPROVED, PENDING
from kartai_brs.ui.main_window import STEP_TITLES, MainWindow


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def wait(cond, ms=30000):
    """Koşul sağlanana kadar olay döngüsünü işletir. Süre dolarsa takılmanın yeri görülsün diye iş parçacıkları yazılır."""
    start = time.monotonic()
    while not cond():
        if time.monotonic() - start > ms / 1000:
            faulthandler.dump_traceback(file=sys.__stderr__, all_threads=True)
            raise AssertionError("zaman aşımı")
        loop = QEventLoop()                  # QTest.qWait arka plan işini 15 kat yavaşlatıyor (GIL'i bırakmıyor)
        QTimer.singleShot(10, loop.quit)
        loop.exec()
    took = time.monotonic() - start
    if took > 3:
        print(f"yavaş bekleme: {took:.1f} sn", file=sys.__stderr__)


@pytest.fixture
def window(app, tmp_path, board_doc):
    (tmp_path / "ds").mkdir()
    (tmp_path / "ds" / "SYN5400RGYT.json").write_text("{}")
    (tmp_path / "b_analiz.json").write_text(json.dumps(board_doc), encoding="utf-8")
    wb = Workbook()
    for r in (["Bölüm", "İyi Örnek", "Kötü Örnek"], ["2.2 Power", "The board shall accept [V_IN].", "should"]):
        wb.active.append(r)
    wb.save(tmp_path / "ornek.xlsx")
    w = MainWindow(AppConfig(analysis_file=str(tmp_path / "b_analiz.json"), datasheet_dir=str(tmp_path / "ds"),
                             examples_file=str(tmp_path / "ornek.xlsx")))
    wait(lambda: w.state.datasheets is not None and w.state.datasheets.matched)
    yield w
    w.close()


def test_flow(window):
    w = window
    assert w.step_list.count() == len(STEP_TITLES) == w.stack.count()
    assert "SYN-TMP1" in w.input_page.sheets.status.text() and w.input_page.table.rowCount() == 1
    page = w.outline_page
    page.approve.click()
    assert w.state.outline_approved and w.write_page.checks["outline"].text().startswith("✓")
    row = next(i for i, s in enumerate(w.state.outline) if s.functional)
    page.table.item(row, 1).setText("Primary Power Block")
    assert w.state.outline[row].title == "Primary Power Block" and not w.state.outline_approved
    page.table.item(row, 0).setCheckState(Qt.Unchecked)
    assert not w.state.outline[row].include and w.state.outline[row + 1].number == "3.2"
    page.add_section("Ek blok")
    assert [s.title for s in w.state.outline if s.functional][-1] == "Ek blok"

    w.write_page.tables.click()
    rp, reqs = w.review_page, w.state.requirements
    assert rp.table.rowCount() == 3 == len(reqs)
    rp.accept.click()
    assert reqs[0].status == APPROVED
    rp.text.setPlainText("The board shall …")
    assert reqs[0].text == "The board shall …" and reqs[0].edited and reqs[0].status == PENDING
    rp.table.selectRow(1)
    rp.values.item(2, 1).setText("RESET_N")
    assert reqs[1].table[3][1] == "RESET_N"
    rp.filter.setCurrentIndex(rp.filter.findData("flag"))
    assert rp.table.isRowHidden(2) and not rp.table.isRowHidden(1)
    w.toggle_theme()
    w.toggle_theme()


def test_settings_saves_key_outside_config(window):
    s = window.settings_page
    s.url.setText("https://sunucu/v1")
    s.name.setText("model-x")
    s.key.setText("gizli-123")
    s.save_button.click()
    cfg = load_config()
    assert cfg.model.model_name == "model-x" and "gizli-123" not in json.dumps(cfg.to_dict())
    assert keystore.get_api_key("model1") == ("gizli-123", "session") and not s.key.text()
    s.delete_key.click()
    assert keystore.get_api_key("model1")[0] is None


def test_missing_files_do_not_break_start(app, tmp_path):
    w = MainWindow(AppConfig(analysis_file=str(tmp_path / "yok.json"), examples_file=str(tmp_path / "yok.xlsx"),
                             datasheet_dir=str(tmp_path / "yok")))
    wait(lambda: "açılamadı" in w.input_page.analysis.status.text())
    assert not w.write_page.tables.isEnabled()
    w.close()


class FakeClient:
    def __init__(self, model, key):
        self.model = model

    def chat(self, messages):
        from kartai_brs.llm.client import ChatResult
        system, payload = messages[0]["content"], json.loads(messages[1]["content"])
        if "decide which" in system:
            a = {"rules": [{"id": r["id"], "applies": "yes", "reason": "giriş", "targets": [{"subject": "12V", "refs": ["J2.1"]}]}
                           for r in payload["rules"]]}
        elif "for the given rules" in system:
            a = {"requirements": [{"rule": "R2", "text": "The board shall accept 12 V ± TBD on J2.", "basis": ["J2.1"]}]}
        elif "still contain TBD" in system:
            a = {"requirements": [{"id": r["id"], "text": r["text"], "open": [{"what": "tolerans", "why": "system"}]} for r in payload["requirements"]]}
        elif "introductory" in system:
            a = {"purpose": "P", "scope": "S", "architecture": "A"}
        else:
            a = {"requirements": [], "acronyms": []}
        return ChatResult(json.dumps(a), "stop", 10, 10, "m", 0.0, 100)


def test_write_with_model_and_restore_draft(window, tmp_path):
    w, wp = window, window.write_page
    assert not wp.write.isEnabled()
    w.config.model.api_url, w.config.model.model_name = "https://x", "m"
    w.outline_page.approve.click()
    assert wp.write.isEnabled()
    wp.client_factory = FakeClient
    wp.write.click()
    assert not w.outline_page.isEnabled() and not w.input_page.analysis.button.isEnabled()
    wait(lambda: not wp.running)
    assert w.outline_page.isEnabled() and "1 yazıldı" in wp.status.text() and wp.rules.item(0, 2).text() == "Yazıldı"
    wait(lambda: "Yazıldı:" in wp.status.text())                  # dosyalar kendiliğinden, varsayılan klasöre
    assert sorted(p.suffix for p in (tmp_path / "belgeler" / "KartAI BRS").iterdir()) == [".docx", ".xlsx"]
    q = next(q for q in w.state.requirements if q.rule)
    assert q.section == "Power Interface Requirements" and "TBD" in q.flag
    row = w.state.requirements.index(q)
    w.review_page.table.selectRow(row)
    assert "Excel 2. satır" in w.review_page.why.text()
    w.review_page.accept.click()
    w.close()

    again = MainWindow(w.config)
    wait(lambda: again.state.requirements)
    assert again.state.outline_approved and again.state.requirements[row].status == APPROVED
    again.close()


def test_write_error_is_shown(window, tmp_path):
    from kartai_brs.llm.client import LLMError

    class Broken(FakeClient):
        def chat(self, messages):
            raise LLMError("Yetki hatası (401)", status=401)
    w, wp = window, window.write_page
    w.config.model.api_url, w.config.model.model_name = "https://x", "m"
    w.outline_page.approve.click()
    wp.client_factory = Broken
    wp.write.click()
    wait(lambda: not wp.running)
    assert "Yetki hatası" in wp.status.text() and wp.write.isEnabled() and not w.state.requirements
    assert not (tmp_path / "belgeler").exists()


def test_output_writes_files(window, tmp_path):
    w, op = window, window.output_page
    assert not op.button.isEnabled()
    w.write_page.tables.click()
    assert op.button.isEnabled() and op.folder.text().endswith("KartAI BRS")
    out = tmp_path / "out"
    out.mkdir()
    op.folder.setText(str(out))
    op._save()
    op.button.click()
    assert not op.button.isEnabled()
    wait(lambda: op._task is None)
    assert "Yazıldı" in op.result.text() and sorted(p.suffix for p in out.iterdir()) == [".docx", ".xlsx"]
    w.state.requirements[0].section = "Silinen başlık"
    w.state.requirements_changed.emit()
    assert "1 madde yazılmayacak" in op.status.text() and op.button.isEnabled()
    out.rename(tmp_path / "tasindi")
    op.button.click()
    wait(lambda: op._task is None)
    assert "bulunamadı" in op.result.text()
