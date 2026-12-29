"""Uygulama girişi: ``python -m kartai_brs``."""
from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from .config import load_config
    from .ui import workers
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    window = MainWindow(load_config())
    window.show()
    code = app.exec()
    workers.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
