"""6. Çıktı: klasör ve biçim seçimi; dosya yazımı sonraki aşamada bağlanacak."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ...config import AppConfig, save_config
from ...requirements import APPROVED, REJECTED
from .. import theme
from ..state import AppState
from ..widgets import PageHeader, StageNotice, set_status, status_label


class OutputPage(QWidget):
    def __init__(self, config: AppConfig, state: AppState) -> None:
        super().__init__()
        self.config, self.state = config, state
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Çıktı", "Onaylanan maddeler BRS şablonunun başlıkları altında dosyaya yazılır."))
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
        lay.addWidget(StageNotice("Dosya yazımı henüz bağlı değil; model yazımından sonra eklenecek."))
        self.button = theme.mark(QPushButton("BRS dosyalarını yaz"))
        self.button.setEnabled(False)
        line = QHBoxLayout()
        line.addWidget(self.button)
        line.addStretch(1)
        lay.addLayout(line)
        self.status = status_label()
        lay.addWidget(self.status)
        lay.addStretch(1)
        state.requirements_changed.connect(self.refresh)
        self.refresh()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt adı
        self.refresh()                       # onaylar İnceleme ekranında değişmiş olabilir
        super().showEvent(event)

    def refresh(self) -> None:
        reqs = [r for r in self.state.requirements if r.status != REJECTED]
        waiting = sum(1 for r in reqs if r.status != APPROVED)
        set_status(self.status, f"{len(reqs)} madde yazılacak, {waiting} tanesi onay bekliyor." if reqs else "Yazılacak madde yok.")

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
            set_status(self.status, f"Ayarlar yazılamadı: {exc}", False)
