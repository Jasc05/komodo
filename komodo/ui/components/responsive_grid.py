"""Cuadrícula adaptable: reubica sus elementos según el ancho disponible."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QGridLayout, QWidget


class ResponsiveGrid(QWidget):
    """Distribuye widgets en `max(1, ancho // min_item_width)` columnas, sin solapamientos."""

    def __init__(self, min_item_width: int = 340, spacing: int = 16, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._min_w = min_item_width
        self._items: list[QWidget] = []
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spacing)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)

    def set_items(self, items: list[QWidget]) -> None:
        for w in self._items:
            self._grid.removeWidget(w)
            if w not in items:
                w.hide()
                w.deleteLater()
        self._items = list(items)
        self._cols = 0
        self._relayout()

    @property
    def items(self) -> list[QWidget]:
        return list(self._items)

    def _columns_for(self, width: int) -> int:
        spacing = self._grid.horizontalSpacing()
        return max(1, (width + spacing) // (self._min_w + spacing))

    def _relayout(self) -> None:
        cols = self._columns_for(max(self.width(), self._min_w))
        if cols == self._cols and self._grid.count() == len(self._items):
            return
        self._cols = cols
        for w in self._items:
            self._grid.removeWidget(w)
        for i, w in enumerate(self._items):
            self._grid.addWidget(w, i // cols, i % cols)
            w.show()
        for c in range(cols):
            self._grid.setColumnStretch(c, 1)
        for c in range(cols, 8):
            self._grid.setColumnStretch(c, 0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._relayout()
