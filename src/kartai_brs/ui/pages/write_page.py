"""4. Yazım: tabloları kod, cümleleri model yazar; Excel'deki her kuralın sonucu ve nedeni listelenir."""
from __future__ import annotations

import shutil

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QGroupBox, QHBoxLayout, QHeaderView, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ... import keystore
from ...config import LANGUAGES, AppConfig
from ...draft import work_dir
from ...llm.client import LLMClient
from ...requirements import interface_requirements
from ...writer import WriteResult, Writer
from .. import theme
from ..state import AppState
from ..widgets import PageHeader, set_status, status_label
from ..workers import BackgroundTask

RESULTS = {"written": ("Yazıldı", "success"), "skipped": ("Yazılmadı", "faint"), "failed": ("Tamamlanmadı", "danger")}


class WritePage(QWidget):
    written = Signal()                       # yazım eksiksiz bitti: dosyalar kaydedilebilir

    def __init__(self, config: AppConfig, state: AppState) -> None:
        super().__init__()
        self.config, self.state = config, state
        self._task = None
        self._results: list = []
        self._other = False                  # Gözden Geçirme çalışıyor
        self.client_factory = LLMClient
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Yazım", "Excel'deki her satır bir kuraldır: kartta karşılığı varsa maddesi yazılır, yoksa "
                                 "nedeni aşağıda görünür. Dayanağı bulunamayan değer TBD kalır."))
        box = QGroupBox("Hazırlık")
        inner = QVBoxLayout(box)
        self.checks = {k: status_label() for k in ("model", "board", "sheets", "examples", "outline")}
        for label in self.checks.values():
            inner.addWidget(label)
        lay.addWidget(box)
        row = QHBoxLayout()
        self.write = theme.mark(QPushButton("Maddeleri yaz / devam et"))
        self.write.clicked.connect(lambda: self.start())
        self.stop_button = theme.mark(QPushButton("Durdur"), "danger")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(lambda: self.stop())
        self.tables = QPushButton("Yalnız kart tablolarını hazırla")
        self.tables.clicked.connect(lambda: self.make_tables())
        self.fresh = QCheckBox("Baştan yaz")
        self.fresh.setToolTip("Önceki çalıştırmanın kayıtlı model cevaplarını kullanmaz")
        for w in (self.write, self.stop_button, self.tables, self.fresh):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        self.status = status_label()
        lay.addWidget(self.status)
        self.rules = QTableWidget(0, 5)
        self.rules.setHorizontalHeaderLabels(["Satır", "Konu", "Sonuç", "Yazıldığı başlık", "Neden"])
        self.rules.verticalHeader().setVisible(False)
        self.rules.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rules.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.rules.setAlternatingRowColors(True)
        for c, w in enumerate((55, 190, 110, 210)):
            self.rules.setColumnWidth(c, w)
        self.rules.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        tabs = QTabWidget()
        tabs.addTab(self.rules, "Kurallar")
        tabs.addTab(self.log, "Günlük")
        lay.addWidget(tabs, 1)
        state.inputs_changed.connect(self._inputs_changed)
        state.outline_changed.connect(self.refresh)
        state.writing_changed.connect(self._busy)
        self.refresh()

    @property
    def running(self) -> bool:
        return self._task is not None

    def _busy(self, on: bool) -> None:
        self._other = on and not self.running
        self.refresh()

    def _inputs_changed(self) -> None:
        if not self.running:
            self._results = []
            self._fill_rules()
        self.refresh()

    def refresh(self) -> None:
        m, st = self.config.model, self.state

        def show(key, ok, yes, no):
            set_status(self.checks[key], ("✓ " + yes) if ok else ("○ " + no), True if ok else None)
        model, sheet = bool(m.api_url and m.model_name), st.examples
        show("model", model, f"Model: {m.model_name}", "Model girilmemiş (Ayarlar)")
        show("board", st.board is not None, f"Kart: {st.board.name}" if st.board else "", "Şematik analiz JSON'u seçilmemiş (Girdi)")
        show("sheets", st.datasheets is not None and st.datasheets.files > 0,
             f"Datasheet: {len(st.datasheets.matched)} parça eşleşti" + (
                 f"; {len(st.datasheets.missing)} parçanın datasheet'i yok, değerleri TBD kalabilir" if st.datasheets.missing else "") if st.datasheets else "",
             "Datasheet klasörü okunmamış (Girdi); yalnız analiz dosyasındaki datasheet bilgisi kullanılır")
        show("examples", sheet is not None, f"Kurallar: {len(sheet.examples)} satır" if sheet else "",
             "Kural listesi seçilmemiş (Girdi)")
        show("outline", st.outline_approved, "Başlıklar onaylandı", "Başlıklar onaylanmamış (Başlıklar)")
        self.write.setEnabled(not self.running and not self._other and model and st.board is not None and sheet is not None and st.outline_approved)
        self.tables.setEnabled(not self.running and not self._other and st.board is not None)
        self.stop_button.setEnabled(self.running)

    def _confirm_replace(self) -> bool:
        if not any(r.edited or r.status != "pending" for r in self.state.requirements):
            return True
        return QMessageBox.question(self, "Yeniden yaz", "İnceleme ekranındaki düzeltme ve onaylarınız silinecek. "
                                    "Devam edilsin mi?") == QMessageBox.Yes

    def _replace(self, requirements: list) -> None:
        self.state.requirements = requirements
        self.state.requirements_changed.emit()
        self.state.touch()

    def make_tables(self) -> None:
        if not self._confirm_replace():
            return
        found = interface_requirements(self.state.board, self.config.language)
        self._replace(found)
        if found:
            set_status(self.status, f"{len(found)} madde hazırlandı ({LANGUAGES[self.config.language]}). İnceleme ekranında kontrol edin.", True)
        else:
            set_status(self.status, "Kartta dizili konnektör ya da test noktası bulunamadı.", False)

    # --- modelle yazım -------------------------------------------------------
    def start(self) -> None:
        if self.running or not self._confirm_replace():
            return
        st, model, lang = self.state, self.config.model, self.config.language
        cache = work_dir(st.board) / "cevaplar"
        if self.fresh.isChecked():
            shutil.rmtree(cache, ignore_errors=True)
        client = self.client_factory(model, keystore.get_api_key(model.model_id)[0])
        sheets = st.datasheets.matched if st.datasheets else {}
        board, examples, outline = st.board, st.examples, st.outline

        def work(report, token):
            return Writer(board, sheets, examples, outline, client, lang, cache, task.emit_event,
                          lambda done, total: report(done, total, ""), lambda: token.cancelled).run()
        task = self._task = BackgroundTask(work)
        task.signals.progress.connect(self._progress)
        task.signals.event.connect(self.log.appendPlainText)
        task.signals.finished.connect(self._finished)
        task.signals.failed.connect(self._failed)
        task.signals.cancelled.connect(lambda: self._end("Durduruldu. Biten işler saklandı; yeniden başlatınca kaldığı yerden sürer.", None))
        self.log.clear()
        self.bar.setRange(0, 0)
        self.bar.setVisible(True)
        set_status(self.status, "Yazılıyor…")
        self.state.writing_changed.emit(True)
        self.refresh()
        task.start()

    def stop(self) -> None:
        if self._task is not None:
            self._task.token.cancel()
            self.stop_button.setEnabled(False)
            set_status(self.status, "Süren model cevabı bitince duracak…")

    def _progress(self, done: int, total: int, _message: str) -> None:
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)

    def _end(self, text: str, ok: bool | None) -> None:
        self._task = None
        self.bar.setVisible(False)
        self.state.writing_changed.emit(False)
        self.refresh()
        set_status(self.status, text, ok)

    def _failed(self, message: str) -> None:
        self._end("Yazım başlatılamadı ya da yarıda kaldı: " + message.removeprefix("LLMError: "), False)

    def _finished(self, r: WriteResult) -> None:
        self._replace(r.requirements)
        self._results = r.rules
        self._fill_rules()
        n = {s: sum(1 for x in r.rules if x.status == s) for s in RESULTS}
        text = (f"{len(r.requirements)} madde hazır, {sum(1 for q in r.requirements if q.flag)} tanesi kontrol istiyor. "
                f"Kurallar: {n['written']} yazıldı, {n['skipped']} kartta karşılığı yok"
                + (f", {n['failed']} tamamlanmadı" if n["failed"] else "") + ".")
        for line in [*r.notes, *(f"Başarısız: {f}" for f in r.failures)]:
            self.log.appendPlainText(line)
        if r.tbd:
            text += f" {r.tbd} maddede TBD kaldı, nedenleri İnceleme'de."
        if r.uncovered:
            text += f" {r.uncovered} konnektör hattı hiçbir maddede geçmiyor (Günlük)."
        if r.failures:
            text += " Bazı işler başarısız (Günlük); 'Maddeleri yaz / devam et' yalnız onları yeniden sorar. Yazım eksik olduğu için dosya kaydedilmedi."
        self._end(text, not r.failures)
        if r.requirements and not r.failures:
            self.written.emit()

    def show_saved(self, text: str, ok: bool) -> None:
        if not self.running:
            set_status(self.status, f"{self.status.text()} {text}", ok)

    def _fill_rules(self) -> None:
        self.rules.setRowCount(len(self._results))
        for i, x in enumerate(self._results):
            name, color = RESULTS[x.status]
            for c, value in enumerate((x.rule.id[1:], x.rule.example.topic, name, ", ".join(x.sections), x.reason)):
                item = QTableWidgetItem(value)
                item.setToolTip(value if c == 4 else x.rule.example.good if c < 2 else value)
                if c == 2:
                    item.setForeground(theme.qcolor(color))
                self.rules.setItem(i, c, item)

    def on_theme_changed(self) -> None:
        self._fill_rules()
