"""Ekranlar arasında paylaşılan durum."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from ..board import Board, DatasheetScan
from ..examples import ExampleSheet
from ..outline import Section
from ..requirements import Requirement


class AppState(QObject):
    inputs_changed = Signal()
    outline_changed = Signal()
    requirements_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.board: Board | None = None
        self.datasheets: DatasheetScan | None = None
        self.examples: ExampleSheet | None = None
        self.outline: list[Section] = []
        self.outline_approved = False
        self.requirements: list[Requirement] = []
