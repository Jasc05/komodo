"""Etiqueta de una sola línea que recorta con «…» y muestra el texto completo en el tooltip."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QSizePolicy, QWidget
from qfluentwidgets import CaptionLabel


class ElidedLabel(CaptionLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        # qfluentwidgets reenvía __init__(texto, parent) a __init__(parent): se usa la forma sin texto
        super().__init__(parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._apply()

    def _apply(self) -> None:
        width = max(10, self.width())
        elided = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, width)
        if elided != self.text():
            super().setText(elided)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply()
