"""Fila de equipo para «Equipos y conexiones» (acciones 3, 4 y 5)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    FluentIcon,
    PrimaryPushButton,
    StrongBodyLabel,
    ToolTipFilter,
    TransparentToolButton,
)

from komodo.core.controller import AppController
from komodo.ui.components.device_card import NET_TOOLTIPS
from komodo.ui.components.elided_label import ElidedLabel
from komodo.ui.components.state_maps import inventory_pill, net_pill, session_pill
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens
from komodo.ui.theme.icons import KomodoIcons


class DeviceRow(CardWidget):
    connectRequested = Signal(str)
    disconnectRequested = Signal(str)
    editRequested = Signal(str)
    deleteRequested = Signal(str)
    selected = Signal(str)

    def __init__(self, device_id: str, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.device_id = device_id
        self._ctl = controller
        self._state = controller.state
        self.setFixedHeight(76)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 12, 10)
        lay.setSpacing(14)

        self.os_label = QLabel(self)
        self.os_label.setFixedSize(38, 38)
        self.os_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.os_label)

        text = QVBoxLayout()
        text.setSpacing(0)
        self.name_label = StrongBodyLabel("", self)
        self.addr_label = CaptionLabel("", self)
        self.desc_label = ElidedLabel("", self)
        text.addWidget(self.name_label)
        text.addWidget(self.addr_label)
        text.addWidget(self.desc_label)
        lay.addLayout(text, 2)

        pills = QVBoxLayout()
        pills.setSpacing(4)
        self.net_pill = StatusPill("Sin verificar", "neutral", self)
        self.ses_pill = StatusPill("No autenticada", "neutral", self)
        self.inv_pill = StatusPill("Registrado", "info", self)
        pills.addWidget(self.net_pill, 0, Qt.AlignmentFlag.AlignLeft)
        pills.addWidget(self.ses_pill, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addLayout(pills, 1)
        lay.addWidget(self.inv_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self.connect_btn = PrimaryPushButton("Conectar", self)
        self.connect_btn.setFixedWidth(120)
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        self.edit_btn = TransparentToolButton(FluentIcon.EDIT, self)
        self.edit_btn.setToolTip("Editar equipo")
        self.edit_btn.installEventFilter(ToolTipFilter(self.edit_btn))
        self.edit_btn.clicked.connect(lambda: self.editRequested.emit(self.device_id))
        self.delete_btn = TransparentToolButton(FluentIcon.DELETE, self)
        self.delete_btn.setToolTip("Eliminar equipo")
        self.delete_btn.installEventFilter(ToolTipFilter(self.delete_btn))
        self.delete_btn.clicked.connect(lambda: self.deleteRequested.emit(self.device_id))
        lay.addWidget(self.connect_btn)
        lay.addWidget(self.edit_btn)
        lay.addWidget(self.delete_btn)

        self._state.deviceStateChanged.connect(self._on_state)
        self._state.devicesChanged.connect(self.refresh)
        self._state.identityChanged.connect(self._update_buttons)
        self._ctl.busyChanged.connect(self._on_busy)
        self.clicked.connect(lambda: self.selected.emit(self.device_id))
        self.refresh()

    @Slot(str)
    def _on_state(self, device_id: str) -> None:
        if device_id == self.device_id:
            self.refresh()

    @Slot(str, bool)
    def _on_busy(self, device_id: str, _busy: bool) -> None:
        if device_id == self.device_id:
            self._update_buttons()

    def _on_connect_clicked(self) -> None:
        if self._state.is_authenticated(self.device_id):
            self.disconnectRequested.emit(self.device_id)
        else:
            self.connectRequested.emit(self.device_id)

    def refresh(self) -> None:
        dev = self._state.get_device(self.device_id)
        if dev is None:
            return
        pal = tokens.current()
        self.name_label.setText(dev.name)
        self.addr_label.setText(f"{dev.ip or 'sin IP'}:{dev.port} · {'Windows' if dev.os_kind.value == 'windows' else 'Linux'}")
        self.addr_label.setStyleSheet(
            f"font-family: 'Cascadia Mono','JetBrains Mono','DejaVu Sans Mono',monospace; color: {pal.text_secondary};"
        )
        self.desc_label.set_full_text(dev.description or "Sin descripción")
        self.desc_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        self.os_label.setPixmap(KomodoIcons.os_pixmap(dev.os_kind.value, 24, pal.accent_text))
        bg = tokens.current().accent_text.lstrip("#")
        r, g, b = int(bg[0:2], 16), int(bg[2:4], 16), int(bg[4:6], 16)
        self.os_label.setStyleSheet(f"background: rgba({r},{g},{b},0.11); border-radius: 10px;")
        t, v, pulse = net_pill(*self._state.get_net_state(dev.id))
        self.net_pill.set_status(f"Red: {t}", v, pulse)
        self.net_pill.setToolTip(NET_TOOLTIPS.get(self._state.get_net_state(dev.id)[0], ""))
        t, v, pulse = session_pill(self._state.get_session_state(dev.id))
        self.ses_pill.set_status(f"Sesión: {t}", v, pulse)
        t, v, pulse = inventory_pill(dev)
        self.inv_pill.set_status(t, v, pulse)
        self.delete_btn.setVisible(not dev.is_seed)
        self._update_buttons()

    def _update_buttons(self) -> None:
        authenticated = self._state.is_authenticated(self.device_id)
        busy = self._ctl.is_busy(self.device_id)
        self.connect_btn.setText("Desconectar" if authenticated else "Conectar")
        self.connect_btn.setEnabled(not busy and (authenticated or self._ctl.has_identity()))
        if busy:
            self.connect_btn.setToolTip("Hay una operación en curso con este equipo.")
        elif not authenticated and not self._ctl.has_identity():
            self.connect_btn.setToolTip("Identifícate primero para poder conectar.")
        else:
            self.connect_btn.setToolTip("")


