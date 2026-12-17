"""Encabezado de página para KOMODO."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, TitleLabel

from komodo.ui.theme import tokens


class PageHeader(QWidget):
    """Encabezado unificado para las secciones de KOMODO."""

    def __init__(
        self,
        title: str,
        subtitle: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pageHeader")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.setSpacing(4)

        self.title_label = TitleLabel(title, self)
        self.subtitle_label = CaptionLabel(subtitle, self)
        self.subtitle_label.setTextColor(
            tokens.LIGHT_PALETTE.text_secondary,
            tokens.DARK_PALETTE.text_secondary,
        )

        layout.addWidget(self.title_label)
        layout.addWidget(self.subtitle_label)
