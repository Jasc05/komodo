"""Tarjeta KPI con cifra que cuenta de forma ascendente."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget, FluentIcon, FluentIconBase

from komodo.ui.theme import animations, tokens


class KpiTile(CardWidget):
    def __init__(self, title: str, icon: FluentIconBase = FluentIcon.INFO, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(92)
        self._value = 0
        self._suffix = ""
        self._anim = None

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 14, 18, 14)
        row.setSpacing(14)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(40, 40)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon = icon
        row.addWidget(self.icon_label)

        col = QVBoxLayout()
        col.setSpacing(0)
        self.value_label = QLabel("0", self)
        self.title_label = CaptionLabel(title, self)
        self.sub_label = CaptionLabel("", self)
        col.addWidget(self.value_label)
        col.addWidget(self.title_label)
        col.addWidget(self.sub_label)
        row.addLayout(col, 1)
        self.update_style()

    def update_style(self) -> None:
        pal = tokens.current()
        self.value_label.setStyleSheet(
            f"font-size: 28px; font-weight: 700; color: {pal.text_primary}; background: transparent;"
        )
        self.title_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.sub_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        accent = QColor(pal.accent_text)
        self.icon_label.setPixmap(self._icon.icon(color=accent).pixmap(24, 24))
        bg = QColor(pal.accent_text)
        bg.setAlpha(28)
        self.icon_label.setStyleSheet(
            f"background: rgba({bg.red()},{bg.green()},{bg.blue()},{bg.alpha()}); border-radius: 10px;"
        )

    def set_value(self, value: int, suffix: str = "", subtitle: str = "") -> None:
        """Cambia la cifra con cuenta ascendente (salta directo si se reducen animaciones)."""
        self._suffix = suffix
        self.sub_label.setText(subtitle)
        self.sub_label.setVisible(bool(subtitle))
        if value == self._value:
            self.value_label.setText(f"{value}{suffix}")
            return
        start = self._value
        self._value = value
        if animations.reduce_motion():
            self.value_label.setText(f"{value}{suffix}")
            return
        self._anim = animations.make_value_animation(
            start, value, self._on_tick, animations.DURATION_COUNT, self
        )

    def _on_tick(self, v) -> None:
        self.value_label.setText(f"{int(round(float(v)))}{self._suffix}")
