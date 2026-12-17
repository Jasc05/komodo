"""Confirmación de la huella de la clave de host (confianza en el primer uso)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, MessageBoxBase, SubtitleLabel

from komodo.ui.theme import tokens


class HostKeyDialog(MessageBoxBase):
    def __init__(self, parent: QWidget, device_name: str, address: str, fingerprint: str) -> None:
        super().__init__(parent)
        pal = tokens.current()
        self.viewLayout.addWidget(SubtitleLabel("Primera conexión con este equipo", self))
        msg = BodyLabel(
            f"KOMODO no conocía la identidad de {device_name} ({address}). "
            "Si la huella coincide con la que entrega el docente, confía en ella para continuar.",
            self,
        )
        msg.setWordWrap(True)
        self.viewLayout.addWidget(msg)
        self.viewLayout.addWidget(CaptionLabel("Huella digital (SHA256)", self))
        fp = BodyLabel(fingerprint, self)
        fp.setWordWrap(True)
        fp.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fp.setStyleSheet(
            f"font-family: 'Cascadia Mono','DejaVu Sans Mono',monospace; color: {pal.text_primary};"
        )
        self.viewLayout.addWidget(fp)
        self.yesButton.setText("Confiar y conectar")
        self.cancelButton.setText("Cancelar")
        self.widget.setMinimumWidth(480)
