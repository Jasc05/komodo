"""Encabezado con el equipo activo y el estado de su sesión (para las tarjetas por pestañas)."""

from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
from qfluentwidgets import CaptionLabel, StrongBodyLabel

from komodo.core.state import AppState
from komodo.ui.components.state_maps import session_pill
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens
from komodo.ui.theme.icons import KomodoIcons


class ActiveDeviceHeader(QWidget):
    """Muestra «raspi01 · 192.168.0.11:22 · [Autenticada]» y se actualiza sola."""

    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = state
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.icon = QLabel(self)
        self.icon.setFixedSize(24, 24)
        self.name_label = StrongBodyLabel("", self)
        self.addr_label = CaptionLabel("", self)
        self.addr_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.pill = StatusPill("No autenticada", "neutral", self)
        lay.addWidget(self.icon)
        lay.addWidget(self.name_label)
        lay.addWidget(self.addr_label)
        lay.addStretch(1)
        lay.addWidget(self.pill)
        state.activeDeviceChanged.connect(self._on_change)
        state.sessionChanged.connect(self._on_change)
        state.devicesChanged.connect(self.refresh)
        self.refresh()

    @Slot(str)
    def _on_change(self, _device_id: str) -> None:
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        dev = self._state.active_device
        if dev is None:
            self.name_label.setText("Sin equipo activo")
            self.addr_label.setText("")
            self.icon.clear()
            self.pill.set_status("No autenticada", "neutral")
            return
        self.icon.setPixmap(KomodoIcons.os_icon(dev.os_kind.value).pixmap(22, 22))
        self.name_label.setText(dev.name)
        self.addr_label.setText(f"{dev.ip}:{dev.port}")
        text, variant, pulse = session_pill(self._state.get_session_state(dev.id))
        self.pill.set_status(text, variant, pulse)
