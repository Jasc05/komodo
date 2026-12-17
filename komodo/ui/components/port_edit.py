"""Campo numérico de puerto TCP (1-65535) con la API mínima de un SpinBox."""

from __future__ import annotations

from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QWidget
from qfluentwidgets import LineEdit


class PortEdit(LineEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setValidator(QIntValidator(0, 99999, self))
        self.setMaxLength(5)
        self.setPlaceholderText("22")
        self.setText("22")

    def setValue(self, value: int) -> None:
        self.setText(str(int(value)))

    def value(self) -> int:
        """Devuelve el puerto escrito, o 0 si el campo está vacío (lo rechaza el validador)."""
        text = self.text().strip()
        return int(text) if text.isdigit() else 0
