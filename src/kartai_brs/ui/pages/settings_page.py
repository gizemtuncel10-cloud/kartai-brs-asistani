"""1. Ayarlar: model bağlantısı ve API anahtarı."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLineEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from ... import keystore
from ...config import AppConfig, ModelConfig, save_config
from ...llm.client import LLMClient
from .. import theme
from ..widgets import PageHeader, set_status, status_label
from ..workers import BackgroundTask

KEY_SOURCES = {"keyring": "Kayıtlı (Windows anahtar deposunda)", "file": "Kayıtlı (Windows kullanıcısına şifreli dosyada)",
               "env": "Ortam değişkeninden okunuyor", "session": "Yalnız bu oturum için bellekte", "none": "Girilmemiş"}
SSL_MODES = [("on", "Açık"), ("off", "Kapalı"), ("custom_ca", "Özel CA dosyası")]


class SettingsPage(QWidget):
    config_saved = Signal()

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self._task = None
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Ayarlar", "BRS maddelerini yazacak modelin bağlantısı. Veri yalnız buraya girdiğiniz adrese gider."))

        box = QGroupBox("Model")
        form = QFormLayout(box)
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://sunucu/v1")
        self.name = QLineEdit()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Yeni anahtar (boş bırakırsanız kayıtlı anahtar kalır)")
        self.key_status = status_label()
        self.delete_key = theme.mark(QPushButton("Anahtarı sil"), "danger")
        self.delete_key.clicked.connect(lambda: self._delete_key())
        key_row = QHBoxLayout()
        key_row.addWidget(self.key_status, 1)
        key_row.addWidget(self.delete_key)
        form.addRow("Sunucu adresi (API URL)", self.url)
        form.addRow("Model adı", self.name)
        form.addRow("API anahtarı", self.key)
        form.addRow("", key_row)
        lay.addWidget(box)

        adv = QGroupBox("Gelişmiş")
        form = QFormLayout(adv)
        self.window_tokens = self._spin(4_000, 4_000_000, 1_000)
        self.max_output = self._spin(256, 400_000, 1_024)
        self.timeout = self._spin(10, 7_200, 30)
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0, 2)
        self.temperature.setSingleStep(0.1)
        self.ssl = QComboBox()
        for value, text in SSL_MODES:
            self.ssl.addItem(text, value)
        self.ca = QLineEdit()
        self.ca_button = QPushButton("Seç…")
        self.ca_button.clicked.connect(lambda: self._pick_ca())
        self.ssl.currentIndexChanged.connect(lambda _i: self._ssl_changed())
        ca_row = QHBoxLayout()
        ca_row.addWidget(self.ca, 1)
        ca_row.addWidget(self.ca_button)
        form.addRow("Bağlam penceresi (token)", self.window_tokens)
        form.addRow("Maks. çıktı token", self.max_output)
        form.addRow("Zaman aşımı (sn)", self.timeout)
        form.addRow("Sıcaklık", self.temperature)
        form.addRow("SSL doğrulama", self.ssl)
        form.addRow("CA dosyası", ca_row)
        lay.addWidget(adv)

        row = QHBoxLayout()
        self.test_button = QPushButton("Bağlantıyı test et")
        self.save_button = theme.mark(QPushButton("Kaydet"))
        self.test_button.clicked.connect(lambda: self.test())
        self.save_button.clicked.connect(lambda: self.save())
        self.status = status_label()
        row.addWidget(self.save_button)
        row.addWidget(self.test_button)
        row.addWidget(self.status, 1)
        lay.addLayout(row)
        lay.addStretch(1)
        self._load()

    @staticmethod
    def _spin(low: int, high: int, step: int) -> QSpinBox:
        w = QSpinBox()
        w.setRange(low, high)
        w.setSingleStep(step)
        w.setGroupSeparatorShown(True)
        return w

    def _load(self) -> None:
        m = self.config.model
        self.url.setText(m.api_url)
        self.name.setText(m.model_name)
        self.window_tokens.setValue(m.context_window)
        self.max_output.setValue(m.max_output_tokens)
        self.timeout.setValue(int(m.timeout_s))
        self.temperature.setValue(m.temperature)
        self.ssl.setCurrentIndex(max(self.ssl.findData(m.ssl_mode), 0))
        self.ca.setText(m.ca_file)
        self._ssl_changed()
        self._refresh_key()

    def _ssl_changed(self) -> None:
        custom = self.ssl.currentData() == "custom_ca"
        self.ca.setEnabled(custom)
        self.ca_button.setEnabled(custom)

    def _refresh_key(self) -> None:
        _value, source = keystore.get_api_key(self.config.model.model_id)
        text = KEY_SOURCES[source]
        if keystore.keyring_unavailable():
            text += " — Windows anahtar deposu bu oturumda kullanılamıyor"
        set_status(self.key_status, text, True if source != "none" else None)
        self.delete_key.setEnabled(source in ("keyring", "file", "session"))

    def _pick_ca(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "CA dosyası", "", "Sertifika (*.pem *.crt *.cer);;Tümü (*)")
        if path:
            self.ca.setText(path)

    def form_model(self) -> ModelConfig:
        return replace(self.config.model, api_url=self.url.text().strip(), model_name=self.name.text().strip(),
                       context_window=self.window_tokens.value(), max_output_tokens=self.max_output.value(),
                       timeout_s=float(self.timeout.value()), temperature=self.temperature.value(),
                       ssl_mode=self.ssl.currentData(), ca_file=self.ca.text().strip())

    def _delete_key(self) -> None:
        keystore.delete_api_key(self.config.model.model_id)
        self._refresh_key()

    def save(self) -> None:
        self.config.model = self.form_model()
        key = self.key.text().strip()
        if key:
            keystore.set_api_key(self.config.model.model_id, key)
            self.key.clear()
        try:
            save_config(self.config)
        except OSError as exc:
            set_status(self.status, f"Ayarlar yazılamadı: {exc}", False)
            return
        self._refresh_key()
        set_status(self.status, "Kaydedildi.", True)
        self.config_saved.emit()

    def test(self) -> None:
        """Formdaki kaydedilmemiş değerlerle dener."""
        model = self.form_model()
        if not model.api_url or not model.model_name:
            set_status(self.status, "Önce sunucu adresini ve model adını girin.", False)
            return
        key = self.key.text().strip() or keystore.get_api_key(model.model_id)[0]
        self.test_button.setEnabled(False)
        set_status(self.status, "Deneniyor…")
        self._task = BackgroundTask(lambda _report, _token: LLMClient(model, key).test_connection())
        self._task.signals.finished.connect(self._tested)
        self._task.signals.failed.connect(self._test_failed)
        self._task.start()

    def _tested(self, r: dict) -> None:
        self.test_button.setEnabled(True)
        set_status(self.status, f"Bağlantı tamam ({r['elapsed_s']:.1f} sn). JSON cevabı: {'tamam' if r['json_ok'] else 'sorunlu'}, "
                                f"akış: {'açık' if r['stream'] else 'kapalı'}.", True)

    def _test_failed(self, message: str) -> None:
        self.test_button.setEnabled(True)
        set_status(self.status, message.removeprefix("LLMError: "), False)
