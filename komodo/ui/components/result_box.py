"""Resultado de una operación en pantalla: título con símbolo + texto (el estado nunca va solo en color)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, StrongBodyLabel

from komodo.ui.theme import tokens

GLYPHS = {"success": "✔ ", "warning": "▲ ", "error": "✖ ", "info": "ℹ "}


class ResultBox(QWidget):
    """Título y cuerpo seleccionables; oculto hasta que hay un resultado real que mostrar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.title = StrongBodyLabel("", self)
        self.body = BodyLabel("", self)
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.title)
        lay.addWidget(self.body)
        self.hide()

    def show_result(self, title: str, body: str, variant: str) -> None:
        light, dark = tokens.LIGHT_PALETTE, tokens.DARK_PALETTE
        colors = {"success": (light.success, dark.success), "warning": (light.warning, dark.warning),
                  "error": (light.error, dark.error), "info": (light.accent_text, dark.accent_text)}
        self.title.setText(GLYPHS.get(variant, "") + title)
        self.body.setText(body)
        self.title.setTextColor(*colors.get(variant, (light.text_primary, dark.text_primary)))
        self.show()

    def clear(self) -> None:
        self.title.setText("")
        self.body.setText("")
        self.hide()
