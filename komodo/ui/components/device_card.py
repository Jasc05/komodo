"""Tarjeta de equipo del laboratorio (Acción 1) con tres estados independientes."""

from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
    ToolTipFilter,
)

from komodo.core.controller import AppController
from komodo.core.models import NetState, SessionState
from komodo.ui.components.elided_label import ElidedLabel
from komodo.ui.components.state_maps import (
    inventory_pill,
    net_pill,
    relative_time,
    session_pill,
)
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens
from komodo.ui.theme.icons import KomodoIcons

NET_TOOLTIPS = {
    NetState.REACHABLE: "El puerto de administración (SSH 22 o WinRM 5985) aceptó la conexión TCP. Aún no implica sesión autenticada.",
    NetState.PORT_CLOSED: "El equipo respondió, pero el puerto de administración rechazó la conexión (servicio detenido o bloqueado).",
    NetState.NO_RESPONSE: "Tiempo de espera agotado. No implica que el equipo esté apagado: puede haber un cortafuegos.",
    NetState.UNRESOLVED: "No se pudo resolver o interpretar la dirección registrada.",
    NetState.PROBING: "Comprobando el puerto de administración…",
    NetState.UNVERIFIED: "Todavía no se ha comprobado la red de este equipo.",
}


class DeviceCard(CardWidget):
    """Muestra nombre, IP, descripción, estados de inventario/red/sesión y acciones."""

    selected = Signal(str)
    detailsRequested = Signal(str)
    connectRequested = Signal(str)
    disconnectRequested = Signal(str)

    def __init__(self, device_id: str, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.device_id = device_id
        self._ctl = controller
        self._state = controller.state
        self._is_selected = False
        self._progress_text = ""
        self.setMinimumHeight(236)
        self.setObjectName(f"deviceCard_{device_id}")

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # Cabecera: icono de SO, nombre, IP
        head = QHBoxLayout()
        head.setSpacing(12)
        self.os_label = QLabel(self)
        self.os_label.setFixedSize(40, 40)
        self.os_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(self.os_label)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name_label = SubtitleLabel("", self)
        self.ip_label = CaptionLabel("", self)
        names.addWidget(self.name_label)
        names.addWidget(self.ip_label)
        head.addLayout(names, 1)
        self.selected_label = CaptionLabel("", self)
        head.addWidget(self.selected_label, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)

        self.desc_label = ElidedLabel("", self)
        root.addWidget(self.desc_label)

        # Tres estados independientes
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.inv_pill = StatusPill("Registrado", "info", self)
        self.net_pill = StatusPill("Sin verificar", "neutral", self)
        self.ses_pill = StatusPill("No autenticada", "neutral", self)
        for row, (label, pill) in enumerate(
            (("Inventario", self.inv_pill), ("Red", self.net_pill), ("Sesión", self.ses_pill))
        ):
            cap = CaptionLabel(label, self)
            cap.setFixedWidth(68)
            cap.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
            grid.addWidget(cap, row, 0)
            grid.addWidget(pill, row, 1, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(2, 1)
        root.addLayout(grid)

        self.time_label = CaptionLabel("", self)
        self.time_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        root.addWidget(self.time_label)
        root.addStretch(1)

        # Acciones
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.connect_btn = PrimaryPushButton("Conectar", self)
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        self.details_btn = PushButton("Detalles", self)
        self.details_btn.clicked.connect(lambda: self.detailsRequested.emit(self.device_id))
        self.details_btn.setToolTip("Abrir información del equipo en Monitoreo")
        self.details_btn.installEventFilter(ToolTipFilter(self.details_btn))
        actions.addWidget(self.connect_btn, 1)
        actions.addWidget(self.details_btn)
        root.addLayout(actions)

        # Suscripciones (métodos enlazados: se ejecutan en el hilo de interfaz)
        self._state.deviceStateChanged.connect(self._on_state_changed)
        self._state.devicesChanged.connect(self.refresh)
        self._state.identityChanged.connect(self._update_buttons)
        self._state.activeDeviceChanged.connect(self._on_active_changed)
        self._ctl.secondTick.connect(self._update_time)
        self._ctl.connectProgress.connect(self._on_progress)
        self._ctl.busyChanged.connect(self._on_busy_changed)
        self.clicked.connect(lambda: self.selected.emit(self.device_id))
        self.refresh()

    # ------------------------------------------------------------------ eventos

    @Slot(str)
    def _on_state_changed(self, device_id: str) -> None:
        if device_id == self.device_id:
            self.refresh()

    @Slot(str)
    def _on_active_changed(self, device_id: str) -> None:
        self._is_selected = device_id == self.device_id
        self.selected_label.setText("Equipo activo" if self._is_selected else "")
        self.update()

    @Slot(str, int, str)
    def _on_progress(self, device_id: str, percent: int, message: str) -> None:
        if device_id == self.device_id:
            self._progress_text = message
            self._update_time()

    @Slot(str, bool)
    def _on_busy_changed(self, device_id: str, busy: bool) -> None:
        if device_id == self.device_id:
            if not busy:
                self._progress_text = ""
            self._update_buttons()
            self._update_time()

    def _on_connect_clicked(self) -> None:
        if self._state.is_authenticated(self.device_id):
            self.disconnectRequested.emit(self.device_id)
        else:
            self.connectRequested.emit(self.device_id)

    # ------------------------------------------------------------------ actualización

    def refresh(self) -> None:
        dev = self._state.get_device(self.device_id)
        if dev is None:
            return
        pal = tokens.current()
        self.name_label.setText(dev.name)
        self.ip_label.setText(f"{dev.ip or 'sin IP'}:{dev.port}")
        self.ip_label.setStyleSheet(
            f"font-family: 'Cascadia Mono','JetBrains Mono','DejaVu Sans Mono',monospace;"
            f" color: {pal.text_secondary};"
        )
        self.desc_label.set_full_text(dev.description or "Sin descripción")
        self.desc_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.os_label.setPixmap(KomodoIcons.os_pixmap(dev.os_kind.value, 26, pal.accent_text))
        bg = QColor(pal.accent_text)
        bg.setAlpha(28)
        self.os_label.setStyleSheet(
            f"background: rgba({bg.red()},{bg.green()},{bg.blue()},{bg.alpha()}); border-radius: 10px;"
        )
        self.os_label.setToolTip("Windows" if dev.os_kind.value == "windows" else "Linux")

        text, variant, pulse = inventory_pill(dev)
        self.inv_pill.set_status(text, variant, pulse)
        net_state, latency = self._state.get_net_state(dev.id)
        text, variant, pulse = net_pill(net_state, latency)
        self.net_pill.set_status(text, variant, pulse)
        self.net_pill.setToolTip(NET_TOOLTIPS.get(net_state, ""))
        ses_state = self._state.get_session_state(dev.id)
        text, variant, pulse = session_pill(ses_state)
        self.ses_pill.set_status(text, variant, pulse)
        info = self._state.get_session_info(dev.id)
        if ses_state == SessionState.AUTHENTICATED and info:
            tip = f"Usuario: {info.get('user', '—')} · Privilegios: {info.get('privilege', 'No disponible')}"
            if info.get("destination_verified") is False:
                tip += "\nAtención: el destino no coincide con el inventario."
            self.ses_pill.setToolTip(tip)
        else:
            self.ses_pill.setToolTip("")
        self._is_selected = self._state.active_device_id == dev.id
        self.selected_label.setText("Equipo activo" if self._is_selected else "")
        self.selected_label.setStyleSheet(f"color: {pal.accent_text}; font-weight: 600;")
        self._update_buttons()
        self._update_time()
        self.update()

    def _update_buttons(self) -> None:
        dev = self._state.get_device(self.device_id)
        if dev is None:
            return
        authenticated = self._state.is_authenticated(dev.id)
        busy = self._ctl.is_busy(dev.id)
        if authenticated:
            self.connect_btn.setText("Desconectar")
            self.connect_btn.setIcon(None)
        else:
            self.connect_btn.setText("Conectar")
        self.connect_btn.setEnabled(not busy and (authenticated or self._ctl.has_identity()))
        if busy:
            self.connect_btn.setToolTip("Hay una operación en curso con este equipo.")
        elif not authenticated and not self._ctl.has_identity():
            self.connect_btn.setToolTip("Identifícate primero para poder conectar.")
        else:
            self.connect_btn.setToolTip("")

    @Slot()
    def _update_time(self) -> None:
        if self._progress_text:
            self.time_label.setText(self._progress_text)
            return
        ts = self._state.get_net_checked_at(self.device_id)
        if ts is None:
            self.time_label.setText("Aún sin comprobar")
            return
        age = time.time() - ts
        stale = age > 2 * max(5, int(self._ctl.settings.net_probe_interval_s or 15))
        text = f"Última comprobación: {relative_time(age)}"
        if stale and self._ctl.settings.net_probe_interval_s:
            text += " · desactualizado"
        self.time_label.setText(text)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._is_selected:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor(tokens.current().accent_text), 2)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
            p.end()

