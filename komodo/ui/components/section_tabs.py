"""Pestañas internas de una tarjeta: selector segmentado + páginas apiladas."""

from __future__ import annotations

from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import SegmentedWidget


class SectionTabs(QWidget):
    """Un `SegmentedWidget` que cambia entre varias páginas (una por acción)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        self.selector = SegmentedWidget(self)
        self.stack = QStackedWidget(self)
        lay.addWidget(self.selector)
        lay.addWidget(self.stack, 1)
        self._pages: dict[str, QWidget] = {}
        self.selector.currentItemChanged.connect(self._on_changed)

    def add_tab(self, key: str, text: str, page: QWidget) -> None:
        page.setObjectName(f"tab_{key}")
        self._pages[key] = page
        self.stack.addWidget(page)
        self.selector.addItem(routeKey=key, text=text, onClick=lambda k=key: self.show_tab(k))
        if self.stack.count() == 1:
            self.show_tab(key)

    def show_tab(self, key: str) -> None:
        page = self._pages.get(key)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        self.selector.setCurrentItem(key)

    def _on_changed(self, key: str) -> None:
        page = self._pages.get(key)
        if page is not None and self.stack.currentWidget() is not page:
            self.stack.setCurrentWidget(page)
