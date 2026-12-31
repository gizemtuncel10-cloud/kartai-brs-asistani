"""Kullanıcı gibi baştan sona: her düğmeye fareyle tıklanır, dosyalar gerçek seçme penceresinden yüklenir, model yerel
bir HTTP sunucusudur. Tıklanmayan düğme kalırsa test düşer."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from openpyxl import Workbook
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialogButtonBox, QFileDialog, QInputDialog, QLineEdit, QMessageBox, QPushButton,
)
from test_ui import FakeClient, wait

from kartai_brs import keystore
from kartai_brs.config import AppConfig, load_config
from kartai_brs.requirements import APPROVED, PENDING, REJECTED
from kartai_brs.ui.main_window import MainWindow


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            srv.keys.add(self.headers["authorization"])
            srv.gate.wait(20)
            try:
                system, payload = body["messages"][0]["content"], json.loads(body["messages"][1]["content"])
                if "reviewing an existing" in system:
                    from test_reviewer import answers
                    text = json.dumps(answers(system, payload))
                else:
                    text = FakeClient(None, None).chat(body["messages"]).content
            except (ValueError, IndexError):
                text = '{"ok": true}'
            chunk = {"model": "m", "choices": [{"delta": {"content": text}, "message": {"content": text}, "finish_reason": "stop"}]}
            data = (f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n" if body.get("stream") else json.dumps(chunk)).encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream" if body.get("stream") else "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.keys, srv.gate = set(), threading.Event()
    srv.gate.set()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.gate.set()
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def files(tmp_path, board_doc):
    (tmp_path / "ds").mkdir()
    (tmp_path / "ds" / "SYN5400RGYT.json").write_text("{}")
    (tmp_path / "çıktı klasörü").mkdir()
    (tmp_path / "kart_analiz.json").write_text(json.dumps(board_doc), encoding="utf-8")
    (tmp_path / "bozuk.json").write_text("{")
    (tmp_path / "ca.pem").write_text("x")
    wb = Workbook()
    for r in (["Bölüm", "İyi Örnek", "Kötü Örnek"], ["2.2 Power", "The board shall accept [V_IN].", "should"]):
        wb.active.append(r)
    wb.save(tmp_path / "örnek liste.xlsx")
    wb.save(tmp_path / "eski_brs.xlsx")
    wb = Workbook()
    for r in (["Sınıflandırma", "Kötü Örnek", "İyi Örnek", "BRS Check Requirement", "BRS Check Design"],
              ["Power", "should", "The board shall accept 12 V.", "* Tolerans", "* Gerilim uyumlu mu"]):
        wb.active.append(r)
    wb.save(tmp_path / "kontrol.xlsx")
    (tmp_path / "eski brs.html").write_text("<h2>2.2 Power</h2><p>[A-1] The board shall accept 12V_IN as 12 V on J2.</p>", encoding="utf-8")
    return tmp_path


def test_every_button_and_file_dialog(server, files, monkeypatch):
    app = QApplication.instance() or QApplication([])
    native = QCoreApplication.testAttribute(Qt.AA_DontUseNativeDialogs)
    QCoreApplication.setAttribute(Qt.AA_DontUseNativeDialogs, True)
    w = MainWindow(AppConfig())
    w.show()
    clicked, problems = set(), []

    def click(button):
        assert button.isVisible() and button.isEnabled(), f"tıklanamıyor: {button.text()}"
        clicked.add(button)
        QTest.mouseClick(button, Qt.LeftButton, pos=button.rect().center() if not isinstance(button, QCheckBox)
                         else button.rect().center().__class__(8, button.height() // 2))

    def dialog(button, act):
        """Düğme bir pencere açar; ``act`` o pencerede kullanıcının yaptığını yapar."""
        done = []

        def handle():
            d = app.activeModalWidget()
            if d is None:
                return
            timer.stop()
            try:
                act(d)
                done.append(1)
            except Exception as exc:  # noqa: BLE001
                problems.append(repr(exc))
                d.reject()
        timer = QTimer()
        timer.timeout.connect(handle)
        timer.start(20)
        QTimer.singleShot(8000, lambda: not done and app.activeModalWidget() and app.activeModalWidget().reject())
        click(button)
        timer.stop()
        assert done and not problems, (button.text(), problems)

    def choose(path):
        def act(d):
            assert isinstance(d, QFileDialog)
            d.findChild(QLineEdit, "fileNameEdit").setText(os.fspath(path))
            box = d.findChild(QDialogButtonBox)
            ok = box.button(QDialogButtonBox.Open) or box.button(QDialogButtonBox.Ok)
            assert ok.isEnabled()
            QTest.mouseClick(ok, Qt.LeftButton)
            if d.isVisible():
                raise AssertionError("pencere dosyayı kabul etmedi")
        return act

    def answer(which):
        return lambda d: QTest.mouseClick(d.button(which), Qt.LeftButton)

    try:
        # 1. Ayarlar
        s = w.settings_page
        click(s.test_button)
        assert "Önce sunucu adresini" in s.status.text()
        QTest.keyClicks(s.url, f"http://127.0.0.1:{server.server_port}/v1")
        QTest.keyClicks(s.name, "m")
        QTest.keyClicks(s.key, "anahtar-1")
        click(s.test_button)
        wait(lambda: s.test_button.isEnabled())
        assert "Bağlantı tamam" in s.status.text(), s.status.text()
        s.ssl.setCurrentIndex(s.ssl.findData("custom_ca"))
        dialog(s.ca_button, choose(files / "ca.pem"))
        assert Path(s.ca.text()) == files / "ca.pem"
        s.ssl.setCurrentIndex(0)
        click(s.save_button)
        assert s.status.text() == "Kaydedildi." and load_config().model.model_name == "m"
        click(w.next_button)

        # 2. Girdi
        ip = w.input_page
        assert w.stack.currentWidget() is ip
        dialog(ip.analysis.button, choose(files / "bozuk.json"))
        wait(lambda: "geçerli bir JSON değil" in ip.analysis.status.text())
        dialog(ip.sheets.button, choose(files / "ds"))
        wait(lambda: "1 datasheet okundu" in ip.sheets.status.text())
        dialog(ip.analysis.button, choose(files / "kart_analiz.json"))
        wait(lambda: w.state.datasheets is not None and w.state.datasheets.matched)
        assert "SYNBOARD" in ip.analysis.status.text() and "1 tanesi eşleşti" in ip.sheets.status.text()
        dialog(ip.analysis.button, choose(files / "bozuk.json"))
        wait(lambda: "Önceki kart kullanılıyor: SYNBOARD" in ip.analysis.status.text())
        assert Path(ip.analysis.edit.text()) == files / "kart_analiz.json"
        dialog(ip.examples.button, choose(files / "örnek liste.xlsx"))
        assert "1 iyi, 1 kötü" in ip.examples.status.text() and ip.table.rowCount() == 1
        dialog(ip.sample.button, choose(files / "eski_brs.xlsx"))
        assert ip.sample.edit.text() and load_config().sample_brs_file
        click(ip.clear_sample)
        assert not ip.sample.edit.text() and not load_config().sample_brs_file
        dialog(ip.examples.button, lambda d: d.reject())                    # vazgeçince seçim durur
        assert w.state.examples is not None and ip.examples.edit.text()
        click(w.next_button)

        # 3. Başlıklar
        o = w.outline_page

        def row_of(title):
            return next(i for i, x in enumerate(w.state.outline) if x.title == title)

        def names():
            return [x.title for x in w.state.outline if x.functional]
        first = names()
        o.table.selectRow(row_of(first[0]))
        click(o.down)
        assert names()[:2] == [first[1], first[0]]
        click(o.up)
        assert names() == first
        dialog(o.add, lambda d: (isinstance(d, QInputDialog) and d.setTextValue("Ek blok"), d.accept()))
        assert names()[-1] == "Ek blok"
        o.table.clearSelection()
        o.table.selectRow(row_of("Ek blok"))
        o.table.selectionModel().select(o.table.model().index(row_of(first[1]), 1),
                                        o.table.selectionModel().SelectionFlag.Select | o.table.selectionModel().SelectionFlag.Rows)
        click(o.merge)
        assert "Ek blok" not in names()
        click(o.reset)
        assert names() == first
        click(o.approve)
        assert w.state.outline_approved
        click(w.next_button)

        # 4. Yazım
        wp = w.write_page
        click(wp.tables)
        assert len(w.state.requirements) == 3
        w.state.requirements[0].status = APPROVED
        dialog(wp.write, answer(QMessageBox.No))
        assert not wp.running and w.state.requirements[0].status == APPROVED
        server.gate.clear()
        dialog(wp.write, answer(QMessageBox.Yes))
        assert wp.running and not ip.examples.button.isEnabled()
        click(wp.stop_button)
        server.gate.set()
        wait(lambda: not wp.running)
        assert ip.examples.button.isEnabled() and wp.write.isEnabled()
        w.state.requirements[0].status = PENDING
        click(wp.fresh)
        assert wp.fresh.isChecked()
        click(wp.write)
        wait(lambda: not wp.running)
        assert "1 yazıldı" in wp.status.text(), wp.status.text()
        wait(lambda: "Yazıldı:" in wp.status.text())                   # otomatik kayıt
        assert server.keys == {"Bearer anahtar-1"}
        click(w.next_button)

        # 5. İnceleme
        rp = w.review_page
        rp.table.selectRow(1)
        for button, status in ((rp.accept, APPROVED), (rp.reject, REJECTED), (rp.reset, PENDING), (rp.accept, APPROVED)):
            click(button)
            assert w.state.requirements[1].status == status
        click(w.next_button)

        # 6. Çıktı
        op = w.output_page
        out = files / "çıktı klasörü"
        pick = next(b for b in op.findChildren(QPushButton) if b.text() == "Seç…")
        dialog(pick, choose(out))
        assert Path(op.folder.text()) == out
        click(op.word)
        click(op.excel)
        assert not op.button.isEnabled()
        click(op.excel)
        click(op.word)
        click(op.button)
        wait(lambda: op._task is None)
        assert sorted(p.suffix for p in out.iterdir()) == [".docx", ".xlsx"], op.result.text()
        def see(d):
            assert d.windowTitle() == "Blok şeması" and d.picture.pixmap().width() > 300
            d.accept()
        # Şema arka planda çizilir, pencere sonra açılır; exec() olay döngüsünde beklenir.
        shown = []
        timer = QTimer()
        timer.timeout.connect(lambda: app.activeModalWidget() and (see(app.activeModalWidget()), shown.append(1)))
        timer.start(20)
        click(op.diagram_button)
        wait(lambda: shown)
        timer.stop()
        opened = []
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())))
        click(op.open_button)
        assert opened == [out]

        # 7. Gözden geçirme
        click(w.next_button)
        cp = w.check_page
        assert "BRS dosyası" in cp.status.text() and not cp.start_button.isEnabled()
        assert "yalnız iyi / kötü örneklere göre" in cp.rules_status.text()
        w.step_list.setCurrentRow(1)
        dialog(ip.examples.button, choose(files / "kontrol.xlsx"))
        assert "Gözden geçirme: 1 yazım, 1 tasarım" in ip.examples.status.text() and "Kurallar: 1 satır" in cp.rules_status.text()
        w.step_list.setCurrentRow(6)
        dialog(cp.brs.button, choose(files / "eski brs.html"))
        assert "1 madde, 1 bölüm" in cp.brs.status.text() and cp.table.item(0, 0).text() == "A-1"
        click(cp.quick)
        wait(lambda: not cp.running)
        assert "Yalnız kod kontrolü" in cp.status.text()
        click(cp.design)
        click(cp.design)
        click(cp.fresh)
        server.gate.clear()
        click(cp.start_button)
        assert cp.running and not wp.write.isEnabled() and not ip.analysis.button.isEnabled()
        click(cp.stop_button)
        server.gate.set()
        wait(lambda: not cp.running)
        assert wp.write.isEnabled() and "Durduruldu" in cp.status.text()
        click(cp.start_button)
        wait(lambda: not cp.running)
        assert cp.status.text().startswith("1 madde:") and cp.result.items[0].checked, cp.status.text()
        assert "Rapor kaydedildi" in cp.status.text() and len(list(out.glob("*Gozden*"))) == 1, cp.status.text()
        dialog(cp.save, choose(out))
        assert "Rapor yazıldı" in cp.status.text() and len(list(out.glob("*Gozden*"))) == 2
        cp.source.setCurrentIndex(cp.source.findData("app"))
        assert cp.table.rowCount() == sum(1 for q in w.state.requirements if q.kind == "Requirement" and not q.table)
        click(w.back_button)
        click(w.back_button)
        assert w.stack.currentWidget() is rp
        click(w.theme_button)
        click(w.theme_button)
        w.step_list.setCurrentRow(0)
        click(s.delete_key)
        assert keystore.get_api_key("model1")[0] is None
        missed = [b.text() for page in [w, *w.pages] for b in page.findChildren(QPushButton) + page.findChildren(QCheckBox)
                  if b not in clicked]
        assert not missed, missed
        if os.environ.get("SHOTS"):
            for i in range(len(w.pages)):
                w.step_list.setCurrentRow(i)
                QTest.qWait(50)
                w.grab().save(f"{os.environ['SHOTS']}/s{i}.png")
    finally:
        w.close()
        QCoreApplication.setAttribute(Qt.AA_DontUseNativeDialogs, native)
