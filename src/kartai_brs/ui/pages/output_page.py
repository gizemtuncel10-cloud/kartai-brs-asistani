"""6. Çıktı: maddeler seçilen klasöre Excel ve Word olarak yazılır."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ...config import AppConfig, save_config
from ...diagram import build_diagram, render_png
from ...export import Figure, build_document, export, unplaced
from ...requirements import APPROVED, REJECTED
from .. import theme
from ..state import AppState, default_output_dir, ready_folder
from ..widgets import PageHeader, set_status, status_label
from ..workers import BackgroundTask


def _figure(board, outline, lang) -> Figure | None:
    d = build_diagram(board, outline, lang)
    return Figure(*render_png(d)) if d.nodes else None


class DiagramDialog(QDialog):
    def __init__(self, figure: Figure, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Blok şeması")
        self.resize(1200, 640)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignCenter)
        pixmap = QPixmap()
        pixmap.loadFromData(figure.png)
        self.picture.setPixmap(pixmap.scaledToWidth(max(int(figure.width), 1), Qt.SmoothTransformation))
        area = QScrollArea()
        area.setWidget(self.picture)
        area.setWidgetResizable(True)
        QVBoxLayout(self).addWidget(area)


class OutputPage(QWidget):
    saved = Signal(str, bool)                # yazım bitince yapılan otomatik kaydın sonucu

    def __init__(self, config: AppConfig, state: AppState) -> None:
        super().__init__()
        self.config, self.state = config, state
        config.output_dir = config.output_dir or str(default_output_dir())
        self._auto = False
        self._task = None
        self._writing = False                # Yazım ya da Gözden Geçirme çalışıyor
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Çıktı", "Çıkarılmamış maddeler BRS başlıklarının altında dosyaya yazılır; onaylanmayanlar "
                                 "taslak olarak işaretlenir. Yazım bitince dosyalar kendiliğinden kaydedilir; "
                                 "İnceleme'de değişiklik yaptıysanız buradan yeniden yazın. Var olan dosyanın üzerine yazılmaz."))
        box = QGroupBox("Dosyalar")
        inner = QVBoxLayout(box)
        self.excel = QCheckBox("Excel: şablondaki 17 sütunla")
        self.word = QCheckBox("Word: okumak ve paylaşmak için")
        self.excel.setChecked(config.write_excel)
        self.word.setChecked(config.write_word)
        row = QHBoxLayout()
        self.folder = QLineEdit(config.output_dir)
        self.folder.setReadOnly(True)
        self.folder.setPlaceholderText("Çıktı klasörü")
        pick = QPushButton("Seç…")
        pick.clicked.connect(lambda: self._pick())
        row.addWidget(self.folder, 1)
        row.addWidget(pick)
        for w in (self.excel, self.word):
            w.toggled.connect(lambda _v: self._save())
            inner.addWidget(w)
        inner.addLayout(row)
        lay.addWidget(box)
        self.button = theme.mark(QPushButton("BRS dosyalarını yaz"))
        self.button.clicked.connect(lambda: self.start())
        self.open_button = QPushButton("Klasörü aç")
        self.open_button.clicked.connect(lambda: self._open_folder())
        line = QHBoxLayout()
        line.addWidget(self.button)
        line.addWidget(self.open_button)
        self.diagram_button = QPushButton("Blok şemasını göster")
        self.diagram_button.setToolTip("Başlıklar ekranındaki seçili bloklar ve konnektörler; Word ve Excel'e 3.1'de eklenir")
        self.diagram_button.clicked.connect(lambda: self.show_diagram())
        line.addWidget(self.diagram_button)
        line.addStretch(1)
        lay.addLayout(line)
        self.status = status_label()
        lay.addWidget(self.status)
        self.result = status_label()
        lay.addWidget(self.result)
        lay.addStretch(1)
        state.requirements_changed.connect(self.refresh)
        state.outline_changed.connect(self.refresh)
        state.inputs_changed.connect(lambda: set_status(self.result, ""))
        state.writing_changed.connect(self._writing_changed)
        self.refresh()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt adı
        self.refresh()                       # onaylar İnceleme ekranında değişmiş olabilir
        super().showEvent(event)

    def _writing_changed(self, writing: bool) -> None:
        self._writing = writing
        self.refresh()

    def refresh(self) -> None:
        lost = {id(r) for r in unplaced(self.state.outline, self.state.requirements)}
        reqs = [r for r in self.state.requirements if r.status != REJECTED and id(r) not in lost]
        waiting = sum(1 for r in reqs if r.status != APPROVED)
        text = f"{len(reqs)} madde yazılacak, {waiting} tanesi onay bekliyor." if reqs else "Yazılacak madde yok."
        if lost:
            titles = dict.fromkeys(r.section for r in self.state.requirements if id(r) in lost)
            text += (f" {len(lost)} madde yazılmayacak, çünkü başlığı belgede yok: {', '.join(titles)}. "
                     "Başlıklar ekranında bu başlığı işaretleyin ya da maddeleri yeniden yazın.")
        if reqs and not self.folder.text():
            text += " Çıktı klasörünü seçin."
        elif reqs and not (self.excel.isChecked() or self.word.isChecked()):
            text += " En az bir dosya biçimi seçin."
        set_status(self.status, text, False if lost else None)
        self.button.setEnabled(bool(reqs and self.folder.text() and (self.excel.isChecked() or self.word.isChecked()))
                               and not self._writing and self._task is None)
        self.open_button.setEnabled(bool(self.folder.text()))
        self.diagram_button.setEnabled(self.state.board is not None and self._task is None)

    def auto_save(self) -> None:
        """Yazım bitince seçili biçimleri çıktı klasörüne kaydeder."""
        self.refresh()
        if self.button.isEnabled():
            self._auto = True
            self.start()
        else:
            self.saved.emit("Dosya kaydedilmedi; Çıktı ekranını kontrol edin.", False)

    def _open_folder(self) -> None:
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(ready_folder(self.config.output_dir)))
        except OSError as exc:
            set_status(self.result, f"Klasör açılamadı: {exc}", False)

    def start(self) -> None:
        if self._task is not None or self.state.board is None:
            return
        board, lang = self.state.board, self.config.language
        outline, reqs = deepcopy(self.state.outline), deepcopy(self.state.requirements)
        folder, excel, word = self.config.output_dir, self.config.write_excel, self.config.write_word

        def work(_report, token):
            doc = build_document(board.name, outline, reqs, lang, _figure(board, outline, lang))
            return export(doc, ready_folder(folder), excel, word, cancelled=lambda: token.cancelled)
        task = self._task = BackgroundTask(work)
        task.signals.finished.connect(lambda paths: self._end("Yazıldı: " + ", ".join(p.name for p in paths), True))
        task.signals.failed.connect(lambda m: self._end("Dosyalar yazılamadı: " + m.split(": ", 1)[-1], False))
        task.signals.cancelled.connect(lambda: self._end("Durduruldu.", None))
        set_status(self.result, "Dosyalar yazılıyor…")
        self.refresh()
        task.start()

    def show_diagram(self) -> None:
        if self._task is not None or self.state.board is None:
            return
        board, outline, lang = self.state.board, deepcopy(self.state.outline), self.config.language
        task = self._task = BackgroundTask(lambda _r, _t: _figure(board, outline, lang))
        task.signals.finished.connect(self._show_figure)
        task.signals.failed.connect(lambda m: self._end("Blok şeması çizilemedi: " + m, False))
        task.signals.cancelled.connect(lambda: self._end("", None))
        self.refresh()
        task.start()

    def _show_figure(self, figure: Figure | None) -> None:
        self._end("" if figure else "Çizilecek blok ya da konnektör yok.", None)
        if figure:
            DiagramDialog(figure, self).exec()

    def _end(self, text: str, ok: bool | None) -> None:
        self._task = None
        set_status(self.result, text, ok)
        self.refresh()
        if self._auto:
            self._auto = False
            self.saved.emit(f"{text} ({self.config.output_dir})" if ok else text, bool(ok))

    def _pick(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Çıktı klasörü", self.config.output_dir)
        if path:
            self.folder.setText(path)
            self._save()

    def _save(self) -> None:
        self.config.write_excel, self.config.write_word = self.excel.isChecked(), self.word.isChecked()
        self.config.output_dir = self.folder.text()
        try:
            save_config(self.config)
        except OSError as exc:
            set_status(self.result, f"Ayarlar yazılamadı: {exc}", False)
        self.refresh()
