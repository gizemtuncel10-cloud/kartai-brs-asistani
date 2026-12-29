"""5. İnceleme: maddeler dayanaklarıyla görülür, düzeltilir ve onaylanır."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QPushButton, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...requirements import APPROVED, PENDING, REJECTED, STATUS_LABELS
from .. import theme
from ..state import AppState
from ..widgets import PageHeader, set_status, status_label

_COLORS = {APPROVED: "success", REJECTED: "faint"}


class ReviewPage(QWidget):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self._current = -1
        self._loading = False
        lay = QVBoxLayout(self)
        lay.addWidget(PageHeader("İnceleme", "Her maddeyi dayanağıyla kontrol edin. \"Kontrol\" sütunu dolu maddelere özellikle bakın."))
        top = QHBoxLayout()
        self.filter = QComboBox()
        for text, value in (("Tüm maddeler", ""), ("Onay bekleyenler", PENDING), ("Kontrol gerektirenler", "flag"),
                            ("Onaylananlar", APPROVED), ("Çıkarılanlar", REJECTED)):
            self.filter.addItem(text, value)
        self.filter.currentIndexChanged.connect(lambda _i: self._apply_filter())
        self.counts = status_label()
        top.addWidget(QLabel("Göster"))
        top.addWidget(self.filter)
        top.addWidget(self.counts, 1)
        lay.addLayout(top)

        split = QSplitter(Qt.Vertical)
        self.table = self._grid(["Bölüm", "Madde", "Kural", "Dayanak", "Kontrol", "Durum"], (190, 420, 55, 150, 190))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._select)
        split.addWidget(self.table)
        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(0, 6, 0, 0)
        self.text = QPlainTextEdit()
        self.text.setMaximumHeight(90)
        self.text.textChanged.connect(self._edited)
        self.caption = QLabel()
        self.values = self._grid([], ())
        self.values.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.values.itemChanged.connect(self._value_edited)
        self.why = status_label()
        dl.addWidget(self.text)
        dl.addWidget(self.why)
        dl.addWidget(self.caption)
        dl.addWidget(self.values, 100)
        dl.addStretch(1)
        split.addWidget(detail)
        split.setSizes([330, 300])
        lay.addWidget(split, 1)
        row = QHBoxLayout()
        self.accept = theme.mark(QPushButton("Onayla"))
        self.reject = QPushButton("Çıkar")
        self.reset = QPushButton("Beklemeye al")
        for button, status in ((self.accept, APPROVED), (self.reject, REJECTED), (self.reset, PENDING)):
            button.clicked.connect(lambda _c=False, s=status: self.set_status_of_selected(s))
            row.addWidget(button)
        row.addStretch(1)
        lay.addLayout(row)
        state.requirements_changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _grid(headers, widths) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setAlternatingRowColors(True)
        for c, w in enumerate(widths):
            t.setColumnWidth(c, w)
        return t

    def refresh(self) -> None:
        self._current = -1
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.state.requirements))
        for r in range(len(self.state.requirements)):
            self._fill_row(r)
        self.table.clearSelection()
        self.table.blockSignals(False)
        self._apply_filter()
        if self.state.requirements:
            self.table.selectRow(0)
        self._select()

    def _fill_row(self, r: int) -> None:
        q = self.state.requirements[r]
        status = STATUS_LABELS[q.status] + (" (düzeltildi)" if q.edited else "")
        for c, value in enumerate((q.section, q.text, q.rule, q.basis, q.flag, status)):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            if c == 4 and value:
                item.setForeground(theme.qcolor("warning"))
            elif c == 5 and q.status in _COLORS:
                item.setForeground(theme.qcolor(_COLORS[q.status]))
            self.table.setItem(r, c, item)

    def _apply_filter(self) -> None:
        wanted, reqs = self.filter.currentData(), self.state.requirements
        for r, q in enumerate(reqs):
            self.table.setRowHidden(r, not (not wanted or q.status == wanted or (wanted == "flag" and bool(q.flag))))
        done = sum(1 for q in reqs if q.status == APPROVED)
        set_status(self.counts, f"{len(reqs)} madde, {done} onaylandı, {sum(1 for q in reqs if q.flag)} kontrol gerektiriyor"
                   if reqs else "Henüz madde yok. Yazım ekranında hazırlayın.")

    def _rows(self) -> list[int]:
        return [r for r in sorted({i.row() for i in self.table.selectedIndexes()}) if not self.table.isRowHidden(r)]

    def _select(self) -> None:
        rows = self._rows()
        self._current = rows[0] if rows else -1
        q = self.state.requirements[self._current] if rows else None
        self._loading = True
        self.text.setPlainText(q.text if q else "")
        self.caption.setText(q.caption if q else "")
        self.caption.setVisible(bool(q and q.caption))
        self.values.setVisible(bool(q and q.table))
        self.why.setText("\n".join(x for x in (f"Dayanak: {q.basis}" if q.basis else "", f"Kontrol: {q.flag}" if q.flag else "",
                                               f"Kural: Excel {q.rule[1:]}. satır" if q.rule else "") if x) if q else "")
        table = q.table if q else []
        self.values.setRowCount(max(len(table) - 1, 0))
        self.values.setColumnCount(len(table[0]) if table else 0)
        self.values.setHorizontalHeaderLabels(table[0] if table else [])
        for r, line in enumerate(table[1:]):
            for c, value in enumerate(line):
                self.values.setItem(r, c, QTableWidgetItem(value))
        if table:
            self.values.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._loading = False
        self.text.setEnabled(q is not None)
        for b in (self.accept, self.reject, self.reset):
            b.setEnabled(bool(rows))

    def _touch(self) -> None:
        """Düzeltilen madde yeniden onay ister."""
        q = self.state.requirements[self._current]
        q.edited, q.status = True, PENDING
        self._fill_row(self._current)
        self._apply_filter()
        self.state.touch()

    def _edited(self) -> None:
        if not self._loading and self._current >= 0:
            self.state.requirements[self._current].text = self.text.toPlainText()
            self._touch()

    def _value_edited(self, item) -> None:
        if not self._loading and self._current >= 0:
            self.state.requirements[self._current].table[item.row() + 1][item.column()] = item.text()
            self._touch()

    def set_status_of_selected(self, status: str) -> None:
        for r in self._rows():
            self.state.requirements[r].status = status
            self._fill_row(r)
        self._apply_filter()
        self.state.touch()

    def on_theme_changed(self) -> None:
        for r in range(len(self.state.requirements)):
            self._fill_row(r)
