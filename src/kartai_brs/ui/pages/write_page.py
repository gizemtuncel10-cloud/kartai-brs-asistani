"""4. Yazım: karttan kodla yazılan tablolar; model yazımı sonraki aşamada bağlanacak."""
from __future__ import annotations

from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QMessageBox, QPushButton, QVBoxLayout, QWidget

from ...config import LANGUAGES, AppConfig
from ...requirements import interface_requirements
from .. import theme
from ..state import AppState
from ..widgets import PageHeader, StageNotice, set_status, status_label


class WritePage(QWidget):
    def __init__(self, config: AppConfig, state: AppState) -> None:
        super().__init__()
        self.config, self.state = config, state
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Yazım", "Konnektör listesi ve pin tablolarını kod yazar, gereksinim cümlelerini model yazar."))
        box = QGroupBox("Hazırlık")
        inner = QVBoxLayout(box)
        self.checks = {k: status_label() for k in ("model", "board", "sheets", "examples", "outline")}
        for label in self.checks.values():
            inner.addWidget(label)
        lay.addWidget(box)
        lay.addWidget(StageNotice("Modelle madde yazımı henüz bağlı değil: iyi / kötü örnek listeniz gelince yazım kuralları "
                                  "ona göre kurulacak. Karttan çıkan tablolar şimdiden hazırlanabilir."))
        row = QHBoxLayout()
        self.tables = theme.mark(QPushButton("Kart tablolarını hazırla"))
        self.tables.clicked.connect(lambda: self.make_tables())
        self.write = QPushButton("Maddeleri modelle yaz")
        self.write.setEnabled(False)
        self.write.setToolTip("Sonraki aşamada bağlanacak")
        row.addWidget(self.tables)
        row.addWidget(self.write)
        row.addStretch(1)
        lay.addLayout(row)
        self.status = status_label()
        lay.addWidget(self.status)
        lay.addStretch(1)
        state.inputs_changed.connect(self.refresh)
        state.outline_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        m, st = self.config.model, self.state

        def show(key, ok, yes, no):
            set_status(self.checks[key], ("✓ " + yes) if ok else ("○ " + no), True if ok else None)
        show("model", bool(m.api_url and m.model_name), f"Model: {m.model_name}", "Model girilmemiş (Ayarlar)")
        show("board", st.board is not None, f"Kart: {st.board.name}" if st.board else "", "Şematik analiz JSON'u seçilmemiş (Girdi)")
        show("sheets", st.datasheets is not None and st.datasheets.files > 0,
             f"Datasheet: {len(st.datasheets.matched)} parça eşleşti" if st.datasheets else "", "Datasheet klasörü okunmamış (Girdi)")
        show("examples", st.examples is not None, f"Örnekler: {len(st.examples.examples)} satır" if st.examples else "",
             "İyi / kötü örnek listesi seçilmemiş (Girdi)")
        show("outline", st.outline_approved, "Başlıklar onaylandı", "Başlıklar onaylanmamış (Başlıklar)")
        self.tables.setEnabled(st.board is not None)

    def make_tables(self) -> None:
        if any(r.edited or r.status != "pending" for r in self.state.requirements):
            answer = QMessageBox.question(self, "Yeniden hazırla", "İnceleme ekranındaki düzeltme ve onaylarınız silinecek. "
                                          "Tablolar yeniden hazırlansın mı?")
            if answer != QMessageBox.Yes:
                return
        self.state.requirements = interface_requirements(self.state.board, self.config.language)
        self.state.requirements_changed.emit()
        n = len(self.state.requirements)
        if n:
            set_status(self.status, f"{n} madde hazırlandı ({LANGUAGES[self.config.language]}). İnceleme ekranında kontrol edin.", True)
        else:
            set_status(self.status, "Kartta dizili konnektör bulunamadı.", False)
