"""Ana pencere: soldaki adım listesi ve adım adım ilerleyen ekranlar."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .. import __version__
from ..config import AppConfig
from . import theme, wheel_guard
from .pages.check_page import CheckPage
from .pages.input_page import InputPage
from .pages.outline_page import OutlinePage
from .pages.output_page import OutputPage
from .pages.review_page import ReviewPage
from .pages.settings_page import SettingsPage
from .pages.write_page import WritePage
from .state import AppState
from .workers import shutdown

STEP_TITLES = ["1. Ayarlar", "2. Girdi", "3. Başlıklar", "4. Yazım", "5. İnceleme", "6. Çıktı", "7. Gözden Geçirme"]
APP_NAME = "KartAI"
APP_SUBTITLE = "BRS Asistanı"
APP_TITLE = f"{APP_NAME} {APP_SUBTITLE}"


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.state = AppState()
        self.setWindowTitle(f"{APP_TITLE} {__version__}")
        self.resize(1280, 820)
        theme.apply_theme()
        wheel_guard.install(QApplication.instance())
        self.setWindowIcon(theme.app_icon())

        # Girdi ekranı en son kurulur: kayıtlı dosyaları yüklerken diğer ekranlar sinyallere bağlanmış olsun.
        self.settings_page = SettingsPage(config)
        self.outline_page = OutlinePage(self.state)
        self.write_page = WritePage(config, self.state)
        self.review_page = ReviewPage(self.state)
        self.output_page = OutputPage(config, self.state)
        self.check_page = CheckPage(config, self.state)
        self.input_page = InputPage(config, self.state)
        self.pages = [self.settings_page, self.input_page, self.outline_page, self.write_page, self.review_page,
                      self.output_page, self.check_page]

        self.step_list = QListWidget()
        self.step_list.setObjectName("stepList")
        for title in STEP_TITLES:
            item = QListWidgetItem(title)
            item.setSizeHint(QSize(0, 42))
            self.step_list.addItem(item)
        self.step_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sidebar = self._sidebar()

        self.stack = QStackedWidget()
        for page in self.pages:
            self.stack.addWidget(page)

        self.back_button = QPushButton("← Geri")
        self.next_button = theme.mark(QPushButton("İleri →"))
        self.back_button.clicked.connect(lambda: self.go_to(self.stack.currentIndex() - 1))
        self.next_button.clicked.connect(lambda: self.go_to(self.stack.currentIndex() + 1))
        nav = QHBoxLayout()
        nav.addWidget(self.back_button)
        nav.addStretch(1)
        nav.addWidget(self.next_button)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(24, 18, 24, 14)
        right_layout.addWidget(self.stack, 1)
        right_layout.addLayout(nav)

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(sidebar)
        row.addWidget(right, 1)
        self.setCentralWidget(central)

        self.step_list.currentRowChanged.connect(self._on_step_changed)
        self.settings_page.config_saved.connect(self.write_page.refresh)
        self.settings_page.config_saved.connect(self.check_page.refresh)
        self.write_page.written.connect(self.output_page.auto_save)
        self.output_page.saved.connect(self.write_page.show_saved)
        self.state.save_failed.connect(lambda m: self.statusBar().showMessage(m, 10000))
        self.step_list.setCurrentRow(0)
        self.statusBar().showMessage("Hazır. Veri yalnız Ayarlar'da girdiğiniz sunucuya gönderilir.")

    def _sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("sidebar")
        side.setAttribute(Qt.WA_StyledBackground, True)
        side.setFixedWidth(250)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(14, 20, 14, 14)
        lay.setSpacing(4)
        brand = QHBoxLayout()
        mark = QLabel()
        mark.setObjectName("brandMark")
        mark.setPixmap(theme.app_icon().pixmap(40, 40))
        names = QVBoxLayout()
        names.setSpacing(0)
        title = QLabel(APP_NAME)
        title.setObjectName("brandTitle")
        subtitle = QLabel(APP_SUBTITLE)
        subtitle.setObjectName("brandName")
        sub = QLabel("YAPAY ZEKÂ DESTEKLİ")
        sub.setObjectName("brandSub")
        title.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        title.setFixedHeight(title.sizeHint().height() - 4)
        names.addWidget(title)
        names.addWidget(subtitle)
        names.addSpacing(2)
        names.addWidget(sub)
        names.addStretch(1)
        middle = title.height() + names.spacing() + subtitle.sizeHint().height() / 2
        offset = int(round(middle - mark.sizeHint().height() / 2))
        icon_col = QVBoxLayout()
        icon_col.setContentsMargins(0, max(offset, 0), 0, 0)
        icon_col.addWidget(mark, 0, Qt.AlignTop)
        icon_col.addStretch(1)
        names.setContentsMargins(0, max(-offset, 0), 0, 0)
        brand.addLayout(icon_col)
        brand.addSpacing(6)
        brand.addLayout(names, 1)
        lay.addLayout(brand)
        lay.addSpacing(18)
        lay.addWidget(self.step_list, 1)
        self.theme_button = QPushButton()
        self.theme_button.setToolTip("Koyu / açık tema")
        self.theme_button.clicked.connect(self.toggle_theme)
        self._update_theme_button()
        lay.addWidget(self.theme_button)
        footer = QLabel(f"🔒 Veri yalnız girdiğiniz sunucuya gider\nSürüm {__version__}")
        footer.setObjectName("sidebarFooter")
        footer.setWordWrap(True)
        lay.addSpacing(6)
        lay.addWidget(footer)
        return side

    def _update_theme_button(self) -> None:
        self.theme_button.setText("☀  Açık tema" if theme.mode() == "dark" else "☾  Koyu tema")

    def toggle_theme(self) -> None:
        new = "light" if theme.mode() == "dark" else "dark"
        theme.save_mode(new)
        theme.apply_theme(value=new)
        self._update_theme_button()
        for page in self.pages:
            refresh = getattr(page, "on_theme_changed", None)
            if refresh:
                refresh()

    def go_to(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.step_list.setCurrentRow(index)

    def _on_step_changed(self, index: int) -> None:
        if index < 0:
            return
        self.stack.setCurrentIndex(index)
        self.back_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(self.pages) - 1)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt adı
        self.write_page.stop()
        self.check_page.stop()
        self.state.flush()
        shutdown()
        super().closeEvent(event)
