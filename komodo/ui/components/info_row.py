"""Fila etiqueta/valor con botón de copiar y estilo «No disponible»."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon, ToolTipFilter, TransparentToolButton

from komodo.ui.theme import tokens

UNAVAILABLE = "No disponible"


class InfoRow(QWidget):
    def __init__(self, label: str, parent: QWidget | None = None, mono: bool = False) -> None:
        super().__init__(parent)
        self._mono = mono
        self._value = UNAVAILABLE
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(12)

        self.label = CaptionLabel(label, self)
        self.label.setFixedWidth(150)
        self.label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.value_label = BodyLabel(UNAVAILABLE, self)
        self.value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value_label.setWordWrap(True)
        self.copy_button = TransparentToolButton(FluentIcon.COPY, self)
        self.copy_button.setFixedSize(28, 28)
        self.copy_button.setToolTip("Copiar valor")
        self.copy_button.installEventFilter(ToolTipFilter(self.copy_button))
        self.copy_button.clicked.connect(self._copy)

        lay.addWidget(self.label)
        lay.addWidget(self.value_label, 1)
        lay.addWidget(self.copy_button)
        self.set_value(None)

    @property
    def value(self) -> str:
        return self._value

    def set_value(self, value: str | None, tooltip: str = "") -> None:
        """Muestra el valor o «No disponible» (cursiva, atenuado) si no hay dato."""
        available = bool(value) and value != UNAVAILABLE
        self._value = value if available else UNAVAILABLE
        self.value_label.setText(self._value)
        pal = tokens.current()
        mono = "font-family: 'Cascadia Mono','JetBrains Mono','DejaVu Sans Mono',monospace;" if self._mono else ""
        if available:
            self.value_label.setStyleSheet(f"color: {pal.text_primary}; {mono}")
        else:
            self.value_label.setStyleSheet(f"color: {pal.text_muted}; font-style: italic;")
        self.value_label.setToolTip(tooltip if tooltip else ("No se pudo consultar este dato." if not available else ""))
        self.copy_button.setEnabled(available)

    def _copy(self) -> None:
        if self._value != UNAVAILABLE:
            QGuiApplication.clipboard().setText(self._value)
