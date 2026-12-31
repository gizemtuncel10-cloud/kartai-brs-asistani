"""7. Gözden Geçirme: hazır (HTML) ya da uygulamada yazılan BRS, kural Excel'ine ve karta göre kontrol edilir."""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QProgressBar,
    QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ... import keystore
from ...brs_html import BrsDocument, BrsFileError, read_brs
from ...config import AppConfig, config_dir, save_config
from ...draft import work_dir
from ...export import export_review
from ...llm.client import LLMClient
from ...reviewer import ERROR, INFO, SEVERITY, WARNING, Reviewer, ReviewResult, document_from_requirements
from .. import theme
from ..state import AppState, ready_folder
from ..widgets import PageHeader, set_status, status_label
from ..workers import BackgroundTask
from .input_page import _PathRow

_COLORS = {ERROR: "danger", WARNING: "warning", INFO: "muted"}
DESIGN = {"compliant": "Uyumlu", "mismatch": "Uyuşmuyor", "not_verifiable": "Doğrulanamadı", "": ""}


class CheckPage(QWidget):
    def __init__(self, config: AppConfig, state: AppState) -> None:
        super().__init__()
        self.config, self.state = config, state
        self.client_factory = LLMClient
        self.document: BrsDocument | None = None
        self.result: ReviewResult | None = None
        self._shown = ReviewResult()         # tabloda görünen
        self.source_name = "BRS"
        self._task = None
        self._other = False                  # Yazım ekranı çalışıyor
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Gözden Geçirme", "Maddeler, Excel'deki \"BRS Check Requirement\" sütununa göre kontrol edilir. Girdi ekranında "
                                 "kart yüklüyse şematikle de karşılaştırılır. BRS dosyanız değiştirilmez."))
        box = QGroupBox("Girdiler")
        inner = QVBoxLayout(box)
        row = QHBoxLayout()
        label = QLabel("Gözden geçirilecek BRS")
        label.setMinimumWidth(210)
        self.source = QComboBox()
        self.source.addItem("HTML dosyası", "file")
        self.source.addItem("Uygulamada yazılan BRS", "app")
        self.source.currentIndexChanged.connect(lambda _i: self._source_changed())
        row.addWidget(label)
        row.addWidget(self.source)
        row.addStretch(1)
        inner.addLayout(row)
        self.brs = _PathRow("BRS dosyası (HTML)", "Dışa aktarılmış .html / .htm", self._pick_brs)
        inner.addLayout(self.brs)
        self.rules_status = status_label()
        inner.addWidget(self.rules_status)
        self.design = QCheckBox("Kartla da karşılaştır (BRS Check Design)")
        self.design.setChecked(config.review_design)
        self.design.toggled.connect(lambda v: self._design_changed(v))
        inner.addWidget(self.design)
        self.board_status = status_label()
        inner.addWidget(self.board_status)
        lay.addWidget(box)

        row = QHBoxLayout()
        self.start_button = theme.mark(QPushButton("Gözden geçir / devam et"))
        self.start_button.clicked.connect(lambda: self.start())
        self.quick = QPushButton("Hızlı kontrol (modelsiz)")
        self.quick.setToolTip("Yer tutucu, TBD, belirsiz ifade, tekrar ve kartta olmayan sinyal; model çağrılmaz")
        self.quick.clicked.connect(lambda: self.start(model=False))
        self.stop_button = theme.mark(QPushButton("Durdur"), "danger")
        self.stop_button.clicked.connect(lambda: self.stop())
        self.fresh = QCheckBox("Baştan kontrol et")
        self.fresh.setToolTip("Kayıtlı model cevaplarını kullanmaz")
        self.save = QPushButton("Raporu başka klasöre kaydet…")
        self.save.clicked.connect(lambda: self._save_report())
        for w in (self.start_button, self.quick, self.stop_button, self.fresh, self.save):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        self.status = status_label()
        lay.addWidget(self.status)

        self.filter = QComboBox()
        for text, value in (("Tüm maddeler", ""), ("Hatalı", ERROR), ("Uyarılı", WARNING), ("Tasarımla uyuşmayan", "mismatch"), ("Bulgusuz", "ok")):
            self.filter.addItem(text, value)
        self.filter.currentIndexChanged.connect(lambda _i: self._apply_filter())
        self.table = self._grid(["Madde No", "Bölüm", "Madde", "Sonuç", "Tasarım", "Bulgular"], (95, 150, 330, 75, 100))
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._select)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setSizes([210, 190])
        items = QWidget()
        il = QVBoxLayout(items)
        il.setContentsMargins(0, 4, 0, 0)
        il.addWidget(self.filter, 0, Qt.AlignLeft)
        il.addWidget(split, 1)
        self.general = self._grid(["Sonuç", "Bulgu", "Dayanak"], (75, 700))
        self.general.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.general.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.tabs = QTabWidget()
        self.tabs.addTab(items, "Maddeler")
        self.tabs.addTab(self.general, "Belge ve eksikler")
        self.tabs.addTab(self.log, "Günlük")
        lay.addWidget(self.tabs, 1)

        state.inputs_changed.connect(self._inputs_changed)
        state.requirements_changed.connect(self.refresh)
        state.writing_changed.connect(self._busy)
        if config.review_brs_file:
            self.load_brs(config.review_brs_file)
        self.refresh()

    @staticmethod
    def _grid(headers, widths) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setAlternatingRowColors(True)
        for c, w in enumerate(widths):
            t.setColumnWidth(c, w)
        return t

    @property
    def running(self) -> bool:
        return self._task is not None

    def _busy(self, on: bool) -> None:
        self._other = on and not self.running
        self.refresh()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt adı
        self.refresh()                       # maddeler İnceleme ekranında değişmiş olabilir
        super().showEvent(event)

    # --- girdiler --------------------------------------------------------------
    def _save_config(self) -> None:
        try:
            save_config(self.config)
        except OSError as exc:
            set_status(self.status, f"Ayarlar yazılamadı: {exc}", False)

    def _pick_brs(self) -> None:
        start = str(Path(self.config.review_brs_file).parent) if self.config.review_brs_file else ""
        path = QFileDialog.getOpenFileName(self, "BRS dosyası", start, "BRS (*.html *.htm)")[0]
        if path:
            self.load_brs(path)

    def load_brs(self, path: str) -> None:
        self.brs.edit.setText(path)
        try:
            self.document = read_brs(path)
        except BrsFileError as exc:
            self.document = None
            set_status(self.brs.status, str(exc), False)
        else:
            d = self.document
            set_status(self.brs.status, " ".join([f"{len(d.items)} madde, {len(d.sections)} bölüm okundu. Maddeleri aşağıdaki listeden kontrol edin.",
                                                  *d.warnings]), None if d.warnings else True)
            self.config.review_brs_file = path
            self._save_config()
        self._clear_result()

    def _inputs_changed(self) -> None:
        """Kart ya da kural listesi değişti: eski sonuç artık geçerli değil."""
        if not self.running and self.result is not None:
            self._clear_result()
        self.refresh()

    def _source_changed(self) -> None:
        self._clear_result()

    def _design_changed(self, on: bool) -> None:
        self.config.review_design = on
        self._save_config()
        self.refresh()

    def _current(self) -> BrsDocument | None:
        if self.source.currentData() == "file":
            return self.document
        return document_from_requirements(self.state.outline, self.state.requirements) if self.state.requirements else None

    def _clear_result(self) -> None:
        self.result = None
        doc = self._current()
        self._fill(Reviewer(doc, None, None, None, None).review if doc else ReviewResult())      # okunan maddeler, bulgusuz
        self.refresh()

    def refresh(self) -> None:
        app = self.source.currentData() == "app"
        if app and self.result is None and not self.running:
            doc = self._current()
            shown = [self.table.item(r, 2).text() for r in range(self.table.rowCount())]
            if shown != [i.text for i in (doc.items if doc else [])]:
                self._fill(Reviewer(doc, None, None, None, None).review if doc else ReviewResult())
        board, m, sheet = self.state.board, self.config.model, self.state.checks
        if sheet is None:
            set_status(self.rules_status, "○ Kural listesi seçilmemiş (Girdi).")
        else:
            n = sum(1 for x in sheet.rules if x.check)
            set_status(self.rules_status, f"✓ Kurallar: {len(sheet.rules)} satır, {n} tanesinde BRS Check Requirement dolu" if n else
                       "○ Kural listesinde BRS Check Requirement sütunu yok ya da boş; yalnız iyi / kötü örneklere göre kontrol edilir.", True if n else None)
        if board is None:
            set_status(self.board_status, "○ Kart yüklü değil (Girdi). Yalnız yazım kontrolü yapılır.")
        else:
            set_status(self.board_status, f"✓ Kart: {board.name}", True)
        ready = bool(self.document and self.document.items) if not app else bool(self.state.requirements)
        idle = not self.running and not self._other
        self.brs.button.setEnabled(idle and not app)
        self.source.setEnabled(idle)
        self.design.setEnabled(idle and board is not None)
        self.quick.setEnabled(idle and ready)
        self.start_button.setEnabled(idle and ready and sheet is not None and bool(m.api_url and m.model_name))
        self.stop_button.setEnabled(self.running)
        self.save.setEnabled(idle and self.result is not None)
        if idle and self.result is None:
            missing = [t for ok, t in ((ready, "BRS" if app else "BRS dosyası"), (sheet, "kural listesi (Girdi)"), (m.api_url and m.model_name, "model (Ayarlar)")) if not ok]
            set_status(self.status, "Eksik: " + ", ".join(missing) + "." if missing else "Hazır.")

    # --- çalıştırma ----------------------------------------------------------------
    def start(self, model: bool = True) -> None:
        doc = self._current()
        if self.running or doc is None:
            return
        st, m = self.state, self.config.model
        board, sheets, sheet, design = st.board, st.datasheets.matched if st.datasheets else {}, st.checks, self.design.isChecked()
        cache = (work_dir(board) if board else config_dir() / "calisma") / "gozden"
        if model and self.fresh.isChecked():
            shutil.rmtree(cache, ignore_errors=True)
        client = self.client_factory(m, keystore.get_api_key(m.model_id)[0]) if model else None
        self.source_name = Path(self.config.review_brs_file).stem if self.source.currentData() == "file" else (board.name if board else "BRS")

        name, folder = self.source_name, self.config.output_dir

        def work(report, token):
            r = Reviewer(doc, sheet, board, sheets, client, design, cache_dir=cache, log=task.emit_event,
                            progress=lambda done, total: report(done, total, ""), cancelled=lambda: token.cancelled).run(model)
            self._saved = "", True
            if model and not token.cancelled:                     # hızlı kontrolde rapor yalnız düğmeyle kaydedilir
                if r.failures:
                    self._saved = "Kontrol eksik olduğu için rapor kaydedilmedi.", False
                else:
                    try:
                        self._saved = f"Rapor kaydedildi: {export_review(r, name, ready_folder(folder)).name} ({folder})", True
                    except OSError as exc:
                        self._saved = f"Rapor kaydedilemedi: {exc}", False
            return r
        task = self._task = BackgroundTask(work)
        task.signals.progress.connect(self._progress)
        task.signals.event.connect(self.log.appendPlainText)
        task.signals.finished.connect(self._finished)
        task.signals.failed.connect(lambda text: self._end("Gözden geçirme yarıda kaldı: " + text.removeprefix("LLMError: "), False))
        task.signals.cancelled.connect(lambda: self._end("Durduruldu. Biten işler saklandı; yeniden başlatınca kaldığı yerden sürer.", None))
        self.log.clear()
        self.bar.setRange(0, 0)
        self.bar.setVisible(True)
        set_status(self.status, "Kontrol ediliyor…")
        st.writing_changed.emit(True)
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

    def _finished(self, r: ReviewResult) -> None:
        self.result = r
        self._fill(r)
        for line in [*r.notes, *(f"Başarısız: {f}" for f in r.failures)]:
            self.log.appendPlainText(line)
        n = {s: sum(1 for x in r.items if x.severity == s) for s in SEVERITY}
        text = f"{len(r.items)} madde: {n[ERROR]} hatalı, {n[WARNING]} uyarılı, {len(r.items) - n[ERROR] - n[WARNING]} sorunsuz."
        bad = sum(1 for x in r.items if x.design == "mismatch")
        text += f" {bad} madde tasarımla uyuşmuyor." if bad else ""
        gaps = sum(1 for f in r.document if f.problem.startswith("Eksik gereksinim"))
        text += f" {gaps} olası eksik gereksinim var." if gaps else ""
        if not any(x.checked for x in r.items):
            text += " Yalnız kod kontrolü yapıldı."
        if r.failures:
            text += " Bazı işler başarısız (Günlük); yeniden başlatınca yalnız onlar sorulur."
        note, saved = self._saved
        text += f" {note}" if note else ""
        self._end(text, False if r.failures or not saved else None if n[ERROR] else True)

    # --- sonuç --------------------------------------------------------------------
    def _fill(self, r: ReviewResult) -> None:
        self._shown = r
        self.table.blockSignals(True)
        self.table.setRowCount(len(r.items))
        for i, x in enumerate(r.items):
            values = (x.item.id, x.item.section, x.item.text, SEVERITY.get(x.severity, "Uygun" if x.checked else ""), DESIGN[x.design],
                      " ".join(f.problem for f in x.findings if f.severity != INFO) or " ".join(f.problem for f in x.findings))
            for c, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if c == 3:
                    cell.setForeground(theme.qcolor(_COLORS.get(x.severity, "success")))
                elif c == 4 and x.design in ("compliant", "mismatch"):
                    cell.setForeground(theme.qcolor("success" if x.design == "compliant" else "danger"))
                self.table.setItem(i, c, cell)
        self.table.clearSelection()
        self.table.blockSignals(False)
        self.general.setRowCount(len(r.document))
        for i, f in enumerate(r.document):
            for c, value in enumerate((SEVERITY[f.severity], f.problem, f.basis)):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if c == 0:
                    cell.setForeground(theme.qcolor(_COLORS[f.severity]))
                self.general.setItem(i, c, cell)
        self.general.resizeRowsToContents()
        self.tabs.setTabText(1, f"Belge ve eksikler ({len(r.document)})" if r.document else "Belge ve eksikler")
        self._apply_filter()
        if r.items:
            self.table.selectRow(0)
        self._select()

    def _apply_filter(self) -> None:
        wanted = self.filter.currentData()
        for i, x in enumerate(self._shown.items):
            ok = not wanted or x.severity == wanted or wanted == x.design or wanted == "ok" and x.severity in ("", INFO)
            self.table.setRowHidden(i, not ok)

    def _select(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows or rows[0] >= len(self._shown.items):
            self.detail.setPlainText("")
            return
        x = self._shown.items[rows[0]]
        lines = [f"{x.item.id}  {x.item.text}".strip(), ""]
        for f in x.findings:
            rule = f" [Excel {f.rule[1:]}. satır: {self._shown.topics.get(f.rule, '')}]" if f.rule else ""
            lines.append(f"• {SEVERITY[f.severity]}: {f.problem}{rule}" + (f" Dayanak: {f.basis}" if f.basis else ""))
        if x.rules:
            lines += ["", "Kontrol edilen Excel satırları: " + ", ".join(f"{q[1:]} ({self._shown.topics.get(q, '')})" for q in x.rules)]
        elif x.checked:
            lines += ["", "Excel'de bu maddeye uyan satır bulunamadı; yalnız genel yazım kontrolü yapıldı."]
        if x.suggestion:
            lines += ["", f"Önerilen metin: {x.suggestion}"]
        self.detail.setPlainText("\n".join(lines))

    def _save_report(self) -> None:
        if self.result is None:
            return
        folder = QFileDialog.getExistingDirectory(self, "Rapor klasörü", self.config.output_dir)
        if not folder:
            return
        try:
            path = export_review(self.result, self.source_name, folder)
        except OSError as exc:
            set_status(self.status, f"Rapor yazılamadı: {exc}", False)
            return
        set_status(self.status, f"Rapor yazıldı: {path.name}", True)

    def on_theme_changed(self) -> None:
        self._fill(self._shown)
