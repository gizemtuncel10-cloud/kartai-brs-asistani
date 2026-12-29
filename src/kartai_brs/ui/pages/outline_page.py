"""3. Başlıklar: BRS iskeleti. Fonksiyonel başlıklar düzenlenir ve yazmadan önce onaylanır."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ...outline import SOURCES, Section, build_outline, merge_sections, move_section, renumber
from .. import theme
from ..state import AppState
from ..widgets import PageHeader, set_status, status_label


class OutlinePage(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self._filling = False
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("Başlıklar", "1, 2 ve 4-10. bölümler sabittir. 3. bölümün başlıkları kartın bloklarından "
                                 "önerilir: işaretini kaldırabilir, adını çift tıklayıp değiştirebilir, sıralayabilir "
                                 "ve birleştirebilirsiniz."))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["No", "Başlık", "Dolduran", "Bloklar", "Açıklama"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        h = self.table.horizontalHeader()
        for c, w in enumerate((80, 330, 170, 70)):
            self.table.setColumnWidth(c, w)
        h.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.up = QPushButton("↑ Yukarı")
        self.down = QPushButton("↓ Aşağı")
        self.merge = QPushButton("Seçilenleri birleştir")
        self.add = QPushButton("Başlık ekle…")
        self.reset = QPushButton("Öneriye dön")
        self.reset.setToolTip("Başlıkları kartın bloklarından yeniden önerir")
        self.reset.clicked.connect(lambda: self.reset_outline())
        self.approve = theme.mark(QPushButton("Başlıkları onayla"))
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.merge.clicked.connect(lambda: self._merge())
        self.add.clicked.connect(lambda: self._add())
        self.approve.clicked.connect(lambda: self._approve())
        for b in (self.up, self.down, self.merge, self.add, self.reset):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.approve)
        lay.addLayout(row)
        self.status = status_label()
        lay.addWidget(self.status)
        state.outline_changed.connect(self.refresh)
        state.writing_changed.connect(lambda w: self.setEnabled(not w))
        self.refresh()

    def refresh(self) -> None:
        self._filling = True
        try:
            self.table.setRowCount(len(self.state.outline))
            for r, s in enumerate(self.state.outline):
                values = (s.number, s.title, SOURCES.get(s.source, ""), ", ".join(s.block_ids), s.note)
                for c, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                    if c == 1 and s.functional:
                        flags |= Qt.ItemIsEditable
                    if c == 0 and s.functional:
                        flags |= Qt.ItemIsUserCheckable
                        item.setCheckState(Qt.Checked if s.include else Qt.Unchecked)
                    item.setFlags(flags)
                    item.setToolTip(value)
                    font = item.font()
                    font.setBold(c <= 1 and s.level == 1)
                    item.setFont(font)
                    if s.functional and not s.include:
                        item.setForeground(theme.qcolor("faint"))
                    elif s.functional and c <= 1:
                        item.setForeground(theme.qcolor("accent_text"))
                    self.table.setItem(r, c, item)
        finally:
            self._filling = False
        self._update_buttons()
        if not self.state.outline:
            set_status(self.status, "Önce Girdi ekranında şematik analiz JSON'unu seçin.")
        elif self.state.outline_approved:
            set_status(self.status, "Başlıklar onaylandı.", True)
        else:
            n = sum(1 for s in self.state.outline if s.functional and s.include)
            set_status(self.status, f"{n} fonksiyonel başlık seçili. Yazmadan önce onaylayın.")

    def _selected(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _functional_selected(self) -> list[int]:
        return [r for r in self._selected() if self.state.outline[r].functional]

    def _update_buttons(self) -> None:
        picked = self._functional_selected() if self.state.outline else []
        self.up.setEnabled(len(picked) == 1)
        self.down.setEnabled(len(picked) == 1)
        self.merge.setEnabled(len(picked) >= 2)
        self.add.setEnabled(bool(self.state.outline))
        self.reset.setEnabled(bool(self.state.outline))
        self.approve.setEnabled(bool(self.state.outline) and not self.state.outline_approved)

    def _changed(self) -> None:
        """Her düzenleme onayı düşürür."""
        self.state.outline_approved = False
        self.state.outline_changed.emit()
        self.state.touch()

    def _item_changed(self, item) -> None:
        if self._filling:
            return
        s = self.state.outline[item.row()]
        if item.column() == 0:
            s.include = item.checkState() == Qt.Checked
            renumber(self.state.outline)
        elif item.column() == 1:
            new = item.text().strip() or s.title
            if any(o is not s and o.title == new for o in self.state.outline):
                set_status(self.status, f"'{new}' adında başka bir başlık var.", False)
                self._filling = True
                item.setText(s.title)
                self._filling = False
                return
            for q in self.state.requirements:                 # yazılmış maddeler başlığıyla birlikte taşınır
                if q.section == s.title:
                    q.section = new
            s.title = new
            self.state.requirements_changed.emit()
        self._changed()

    def _move(self, step: int) -> None:
        picked = self._functional_selected()
        if len(picked) == 1:
            row = move_section(self.state.outline, picked[0], step)
            self._changed()
            self.table.selectRow(row)

    def _merge(self) -> None:
        picked = self._functional_selected()
        if len(picked) >= 2:
            titles = [self.state.outline[r].title for r in picked]
            for q in self.state.requirements:
                if q.section in titles:
                    q.section = titles[0]
            self.state.outline = merge_sections(self.state.outline, picked)
            self.state.requirements_changed.emit()
            self._changed()
            self.table.selectRow(picked[0])

    def _add(self) -> None:
        title, ok = QInputDialog.getText(self, "Başlık ekle", "Fonksiyonel başlık:")
        if ok and title.strip():
            self.add_section(title.strip())

    def add_section(self, title: str) -> None:
        if any(s.title == title for s in self.state.outline):
            set_status(self.status, f"'{title}' adında başka bir başlık var.", False)
            return
        at = next(i for i, s in enumerate(self.state.outline) if s.number == "4")
        self.state.outline.insert(at, Section("3.0", title, "manual", "Kullanıcı ekledi"))
        renumber(self.state.outline)
        self._changed()

    def reset_outline(self) -> None:
        self.state.outline = build_outline(self.state.board)
        self._changed()

    def _approve(self) -> None:
        self.state.outline_approved = True
        self.state.outline_changed.emit()
        self.state.touch()

    def on_theme_changed(self) -> None:
        self.refresh()
