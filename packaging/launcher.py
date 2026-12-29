"""PyInstaller giriş noktası. Yakalanmayan hata ayar klasöründeki ``baslatma_hatasi.log`` dosyasına yazılır."""
import sys
import traceback


def _report(exc_type, exc, tb) -> None:
    where = ""
    try:
        from kartai_brs.config import config_dir
        config_dir().mkdir(parents=True, exist_ok=True)
        path = config_dir() / "baslatma_hatasi.log"
        path.write_text("".join(traceback.format_exception(exc_type, exc, tb)), encoding="utf-8")
        where = f"\n\nAyrıntı: {path}"
    except Exception:  # noqa: BLE001 - raporlama ikinci hata üretmesin
        pass
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication(sys.argv)  # noqa: F841
        QMessageBox.critical(None, "KartAI BRS Asistanı", f"Beklenmeyen hata: {exc}{where}")
    except Exception:  # noqa: BLE001
        pass


def self_test() -> int:
    """Derleme kontrolü: arayüz, SSL, Excel okuyucu ve dosya çıktısı .exe içinde çalışıyor mu."""
    import os
    import tempfile
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["KARTAI_BRS_CONFIG_DIR"] = tmp
        from openpyxl import Workbook
        from PySide6.QtWidgets import QApplication

        from kartai_brs.config import AppConfig
        from kartai_brs.examples import read_examples
        from kartai_brs.diagram import Diagram, Edge, Node, render_png
        from kartai_brs.export import Figure, build_document, export
        from kartai_brs.llm.client import ssl_verify
        from kartai_brs.outline import build_outline
        from kartai_brs.ui.main_window import STEP_TITLES, MainWindow
        app = QApplication(sys.argv)  # noqa: F841
        window = MainWindow(AppConfig())
        book = Workbook()
        for row in (["Bölüm", "İyi Örnek", "Kötü Örnek"], ["2.2", "a", "b"]):
            book.active.append(row)
        book.save(os.path.join(tmp, "x.xlsx"))
        figure = Figure(*render_png(Diagram([Node("J1", "J1", "", True), Node("B", "B", column=1)], [Edge("J1", "B", "CAN")])))
        ok = (window.stack.count() == len(STEP_TITLES) and not isinstance(ssl_verify(AppConfig().model), bool)
              and len(read_examples(os.path.join(tmp, "x.xlsx")).examples) == 1
              and len(export(build_document("X", build_outline(None), [], "en", figure), tmp, True, True)) == 2)
        window.close()
    return 0 if ok else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    sys.excepthook = _report
    from kartai_brs.__main__ import main
    sys.exit(main())
