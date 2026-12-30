"""2. Girdi: analiz JSON'u, datasheet klasörü, iyi/kötü örnek listesi, isteğe bağlı örnek BRS."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView,
)

from ...board import BoardError, load_board, scan_datasheets
from ...checks import read_checks
from ...config import LANGUAGES, AppConfig, save_config
from ...examples import ExampleSheetError, read_examples
from .. import theme
from ..state import AppState
from ..widgets import PageHeader, set_status, status_label
from ..workers import BackgroundTask


class _PathRow(QVBoxLayout):
    def __init__(self, title: str, hint: str, on_pick) -> None:
        super().__init__()
        self.setSpacing(4)
        row = QHBoxLayout()
        label = QLabel(title)
        label.setMinimumWidth(210)
        self.edit = QLineEdit()
        self.edit.setReadOnly(True)
        self.edit.setPlaceholderText(hint)
        self.button = QPushButton("Seç…")
        self.button.clicked.connect(lambda: on_pick())
        row.addWidget(label)
        row.addWidget(self.edit, 1)
        row.addWidget(self.button)
        self.status = status_label()
        self.status.setContentsMargins(216, 0, 0, 0)
        self.addLayout(row)
        self.addWidget(self.status)


class InputPage(QWidget):
    def __init__(self, config: AppConfig, state: AppState) -> None:
        super().__init__()
        self.config, self.state = config, state
        self._board_task = self._sheet_task = None
        state.writing_changed.connect(self._lock)
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Girdi", "Kartın verisi ve BRS'nin yazım örnekleri."))

        box = QGroupBox("Dosyalar")
        inner = QVBoxLayout(box)
        self.analysis = _PathRow("Şematik analiz JSON'u", "KARTAI çıktısı: …_analiz.json", self._pick_analysis)
        self.sheets = _PathRow("Datasheet klasörü", "Datasheet JSON'larının klasörü", self._pick_sheets)
        self.examples = _PathRow("Kural listesi (Excel)", "Arayüz, Sınıflandırma, Kötü / İyi Örnek, Ek Bilgi, BRS Generation, BRS Check…", self._pick_examples)
        self.sample = _PathRow("Dolu örnek BRS (isteğe bağlı)", "Başka bir kartın doldurulmuş BRS'si", self._pick_sample)
        for r in (self.analysis, self.sheets, self.examples, self.sample):
            inner.addLayout(r)
        self.clear_sample = QPushButton("Kaldır")
        self.clear_sample.clicked.connect(lambda: self.set_sample(""))
        self.sample.itemAt(0).layout().addWidget(self.clear_sample)
        row = QHBoxLayout()
        label = QLabel("BRS dili")
        label.setMinimumWidth(210)
        self.language = QComboBox()
        for code, name in LANGUAGES.items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(self.language.findData(config.language))
        self.language.currentIndexChanged.connect(lambda _i: self._language_changed())
        row.addWidget(label)
        row.addWidget(self.language)
        row.addStretch(1)
        inner.addLayout(row)
        lay.addWidget(box)

        preview = QGroupBox("Kural listesi")
        pl = QVBoxLayout(preview)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Arayüz", "Bölüm", "İyi örnek", "Kötü örnek", "Ek bilgi", "BRS Generation"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        h = self.table.horizontalHeader()
        for c in range(2, 6):
            h.setSectionResizeMode(c, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 90)
        self.table.setColumnWidth(1, 150)
        pl.addWidget(self.table)
        lay.addWidget(preview, 1)

        # Kayıtlı yollar: ulaşılamayan dosya açılışı düşürmez, satırında nedeni yazar.
        if config.examples_file:
            self.load_examples(config.examples_file)
        self.set_sample(config.sample_brs_file)
        self.sheets.edit.setText(config.datasheet_dir)
        if config.analysis_file:
            self.load_analysis(config.analysis_file)

    # --- seçim -------------------------------------------------------------
    def _open(self, title: str, start: str, pattern: str) -> str:
        return QFileDialog.getOpenFileName(self, title, str(Path(start).parent) if start else "", pattern)[0]

    def _pick_analysis(self) -> None:
        path = self._open("Şematik analiz JSON'u", self.config.analysis_file, "Analiz (*.json)")
        if path:
            self.load_analysis(path)

    def _pick_sheets(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Datasheet klasörü", self.config.datasheet_dir)
        if path:
            self.load_datasheets(path)

    def _pick_examples(self) -> None:
        path = self._open("Kural listesi", self.config.examples_file, "Excel (*.xlsx *.xlsm)")
        if path:
            self.load_examples(path)

    def _pick_sample(self) -> None:
        path = self._open("Dolu örnek BRS", self.config.sample_brs_file, "BRS (*.xlsx *.xlsm *.htm *.html)")
        if path:
            self.set_sample(path)

    def _save(self) -> None:
        try:
            save_config(self.config)
        except OSError as exc:
            self.window().statusBar().showMessage(f"Ayarlar yazılamadı: {exc}", 8000)

    def _language_changed(self) -> None:
        self.config.language = self.language.currentData()
        self._save()

    # --- yükleme -----------------------------------------------------------
    def load_analysis(self, path: str) -> None:
        self.analysis.edit.setText(path)
        self.analysis.button.setEnabled(False)
        set_status(self.analysis.status, "Okunuyor…")
        self._board_task = BackgroundTask(lambda _r, _t: load_board(path))
        self._board_task.signals.finished.connect(self._board_loaded)
        self._board_task.signals.failed.connect(self._board_failed)
        self._board_task.start()

    def _board_loaded(self, board) -> None:
        self.analysis.button.setEnabled(True)
        self.config.analysis_file = str(board.path)
        self._save()
        failed = sum(1 for b in board.blocks if b.get("status") == "failed")
        text = (f"{board.name}: {len(board.components)} parça, {len(board.blocks)} blok, {len(board.connectors)} konnektör, "
                f"{len(board.rails)} ray")
        set_status(self.analysis.status, text + (f". Dikkat: {failed} blok analizde başarısız" if failed else ""), not failed)
        if self.state.set_board(board):
            self.analysis.status.setText(self.analysis.status.text() + ". Bu kartın kayıtlı taslağı açıldı")
        if self.config.datasheet_dir:
            self.load_datasheets(self.config.datasheet_dir)

    def _board_failed(self, message: str) -> None:
        self.analysis.button.setEnabled(True)
        text = _plain(message)
        if self.state.board is not None:             # ekrandaki yol, kullanılan kartı göstersin
            self.analysis.edit.setText(str(self.state.board.path))
            text += f" Önceki kart kullanılıyor: {self.state.board.name}."
        set_status(self.analysis.status, text, False)

    def load_datasheets(self, folder: str) -> None:
        if self._sheet_task is not None:
            self._sheet_task.token.cancel()          # eski kartın eşleştirmesi yenisinin üstüne yazmasın
        self.sheets.edit.setText(folder)
        self.config.datasheet_dir = folder
        self._save()
        set_status(self.sheets.status, "Taranıyor…")
        board = self.state.board
        task = BackgroundTask(lambda _r, _t: scan_datasheets(folder, board))
        task.signals.finished.connect(self._sheets_loaded)
        task.signals.failed.connect(lambda m: set_status(self.sheets.status, _plain(m), False))
        self._sheet_task = task
        task.start()

    def _sheets_loaded(self, scan) -> None:
        self.state.datasheets = scan
        if self.state.board is None:
            set_status(self.sheets.status, f"{scan.files} datasheet okundu. Eşleştirme analiz dosyası seçilince yapılır.")
        else:
            total = len(scan.matched) + len(scan.missing)
            text = f"{scan.files} datasheet okundu, {total} parça numarasının {len(scan.matched)} tanesi eşleşti"
            if scan.missing:
                more = f" (+{len(scan.missing) - 8})" if len(scan.missing) > 8 else ""
                text += ". Datasheet'i olmayan: " + ", ".join(scan.missing[:8]) + more
            empty = [m for m, d in scan.matched.items() if not d.specs]
            if empty:
                text += f". Teknik özellik bölümü okunamayan: {', '.join(empty[:5])}" + (f" (+{len(empty) - 5})" if len(empty) > 5 else "")
            if scan.review:
                text += ". Kontrol edin: " + ", ".join(scan.review[:5]) + (f" (+{len(scan.review) - 5})" if len(scan.review) > 5 else "")
            if scan.errors:
                text += f". Okunamayan dosya: {len(scan.errors)}"
            set_status(self.sheets.status, text, None if scan.missing or scan.errors or scan.review or empty else True)
        self.state.inputs_changed.emit()

    def load_examples(self, path: str) -> None:
        self.examples.edit.setText(path)
        try:
            sheet, checks = read_examples(path), read_checks(path)
        except ExampleSheetError as exc:
            self.state.examples = self.state.checks = None
            self.table.setRowCount(0)
            set_status(self.examples.status, str(exc), False)
            self.state.inputs_changed.emit()
            return
        self.state.examples, self.state.checks = sheet, checks
        self.config.examples_file = path
        self._save()
        good, bad = sum(1 for e in sheet.examples if e.good), sum(1 for e in sheet.examples if e.bad)
        text = f"{len(sheet.sections)} bölümde {good} iyi, {bad} kötü örnek, {sum(1 for e in sheet.examples if e.guidance)} yazım talimatı."
        text += (f" Gözden geçirme: {sum(1 for x in checks.rules if x.check)} yazım, {sum(1 for x in checks.rules if x.design)} tasarım kontrolü, "
                 f"{sum(1 for x in checks.rules if x.method or x.criteria)} doğrulama bilgisi.")
        set_status(self.examples.status, " ".join([text, *sheet.warnings]), None if sheet.warnings else True)
        self.table.setRowCount(len(sheet.examples))
        for r, e in enumerate(sheet.examples):
            for c, value in enumerate((e.interface, e.section or "Genel", e.good, e.bad, e.info, e.guidance)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(r, c, item)
        self._tint()
        self.table.resizeRowsToContents()
        self.state.inputs_changed.emit()

    def set_sample(self, path: str) -> None:
        self.sample.edit.setText(path)
        self.config.sample_brs_file = path
        self._save()
        self.clear_sample.setEnabled(bool(path))
        if not path:
            set_status(self.sample.status, "")
        elif Path(path).is_file():
            set_status(self.sample.status, "Seçildi, ama bu sürüm dosyanın içeriğini henüz okumuyor; BRS'yi etkilemez.")
        else:
            set_status(self.sample.status, "Dosya bulunamadı.", False)

    def _tint(self) -> None:
        for r in range(self.table.rowCount()):
            self.table.item(r, 2).setForeground(theme.qcolor("success"))
            self.table.item(r, 3).setForeground(theme.qcolor("danger"))

    def _lock(self, writing: bool) -> None:
        """Yazım sürerken girdiler değişmesin."""
        for row in (self.analysis, self.sheets, self.examples, self.sample):
            row.button.setEnabled(not writing)
        self.language.setEnabled(not writing)

    def on_theme_changed(self) -> None:
        self._tint()


def _plain(message: str) -> str:
    """BoardError metni zaten Türkçe; sınıf adını gösterme."""
    return message.removeprefix(f"{BoardError.__name__}: ")
