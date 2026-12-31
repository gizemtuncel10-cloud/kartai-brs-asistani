"""Ekranlar arasında paylaşılan durum."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, QTimer, Signal

from ..board import Board, DatasheetScan
from ..checks import CheckSheet
from ..draft import load_draft, save_draft
from ..examples import ExampleSheet
from ..outline import Section, build_outline
from ..requirements import Requirement


def _documents() -> str:
    return QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or str(Path.home())


def default_output_dir() -> Path:
    return Path(_documents()) / "KartAI BRS"


def ready_folder(folder: str) -> str:
    """Varsayılan çıktı klasörü ilk kayıtta açılır; kullanıcının seçtiği klasör silinmişse yeniden oluşturulmaz."""
    if Path(folder) == default_output_dir():
        Path(folder).mkdir(parents=True, exist_ok=True)
    return folder


class AppState(QObject):
    inputs_changed = Signal()
    outline_changed = Signal()
    requirements_changed = Signal()
    writing_changed = Signal(bool)
    save_failed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.board: Board | None = None
        self.datasheets: DatasheetScan | None = None
        self.examples: ExampleSheet | None = None
        self.checks: CheckSheet | None = None        # aynı Excel'in gözden geçirme sütunları
        self.outline: list[Section] = []
        self.outline_approved = False
        self.requirements: list[Requirement] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(800)
        self._timer.timeout.connect(self.flush)

    def set_board(self, board: Board) -> bool:
        """Kartı kurar; bu karta ait taslak varsa sürdürür (True)."""
        self.flush()
        draft = load_draft(board)
        self.board = board
        self.outline, self.outline_approved, self.requirements = draft or (build_outline(board), False, [])
        self.datasheets = None
        self.outline_changed.emit()
        self.requirements_changed.emit()
        self.inputs_changed.emit()
        return bool(draft and self.requirements)

    def touch(self) -> None:
        """Taslak değişti: kısa süre sonra diske yazılır."""
        self._timer.start()

    def flush(self) -> None:
        if not self._timer.isActive() and self.sender() is not self._timer:
            return
        self._timer.stop()
        if self.board is not None:
            try:
                save_draft(self.board, self.outline, self.outline_approved, self.requirements)
            except OSError as exc:
                self.save_failed.emit(f"Taslak kaydedilemedi: {exc}")
