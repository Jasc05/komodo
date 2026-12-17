"""Información del equipo activo (Acción 8)."""

from __future__ import annotations

import time

from PySide6.QtCore import Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    FluentIcon,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
)

from komodo.core.controller import AppController
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.info_row import UNAVAILABLE, InfoRow
from komodo.ui.components.skeleton import SkeletonList
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import animations, tokens
from komodo.ui.theme.icons import KomodoIcons

ROWS = [
    ("hostname", "Nombre del equipo"),
    ("os_name", "Sistema operativo"),
    ("os_version", "Versión"),
    ("architecture", "Arquitectura"),
    ("cpu_model", "Procesador"),
    ("ram", "Memoria instalada"),
    ("board", "Modelo de placa"),
    ("cores", "Núcleos"),
]


class SystemInfoCard(CardWidget):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(12)
        self.os_label = QLabel(self)
        self.os_label.setFixedSize(30, 30)
        self.title_label = SubtitleLabel("Información del equipo", self)
        self.sub_label = CaptionLabel("", self)
        self.sub_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.title_label)
        titles.addWidget(self.sub_label)
        self.session_pill = StatusPill("No autenticada", "neutral", self)
        self.query_btn = PrimaryPushButton(FluentIcon.SYNC, "Consultar", self)
        self.query_btn.clicked.connect(self._on_query)
        self.all_btn = PushButton("Consultar todos los conectados", self)
        self.all_btn.clicked.connect(self._ctl.query_all_system_info)
        self.copy_btn = PushButton(FluentIcon.COPY, "Copiar todo", self)
        self.copy_btn.clicked.connect(self._copy_all)
        head.addWidget(self.os_label)
        head.addLayout(titles, 1)
        head.addWidget(self.session_pill)
        root.addLayout(head)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(self.query_btn)
        bar.addWidget(self.all_btn)
        bar.addWidget(self.copy_btn)
        bar.addStretch(1)
        root.addLayout(bar)

        self.stack = QStackedWidget(self)
        # 0 datos, 1 vacío, 2 cargando
        data = QWidget(self.stack)
        dlay = QVBoxLayout(data)
        dlay.setContentsMargins(0, 0, 0, 0)
        dlay.setSpacing(0)
        self.rows: dict[str, InfoRow] = {}
        for key, label in ROWS:
            row = InfoRow(label, data, mono=key in ("hostname", "cpu_model", "architecture"))
            self.rows[key] = row
            dlay.addWidget(row)
        self.footer = CaptionLabel("", data)
        self.footer.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        dlay.addWidget(self.footer)
        self.empty = EmptyState("Sin sesión", "Conecta este equipo para consultar su información.", "Ir a conectar", self.stack)
        self.empty.actionClicked.connect(on_connect)
        self.skeleton = SkeletonList(7, self.stack)
        self.stack.addWidget(data)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.skeleton)
        root.addWidget(self.stack)

        self._state.activeDeviceChanged.connect(self.refresh)
        self._state.systemInfoChanged.connect(self._on_info)
        self._state.sessionChanged.connect(self._on_info)
        self._state.identityChanged.connect(self.refresh)
        self._state.devicesChanged.connect(self.refresh)
        self._ctl.busyChanged.connect(self._on_busy)
        self.refresh()

    # ------------------------------------------------------------------ eventos

    @Slot(str)
    def _on_info(self, _device_id: str) -> None:
        self.refresh()

    @Slot(str, bool)
    def _on_busy(self, device_id: str, busy: bool) -> None:
        if device_id == self._state.active_device_id:
            self._loading = busy and self._state.is_authenticated(device_id)
            self.refresh()

    def _on_query(self) -> None:
        dev_id = self._state.active_device_id
        if dev_id:
            self._ctl.query_system_info(dev_id)

    def _copy_all(self) -> None:
        dev = self._state.active_device
        lines = [f"Equipo: {dev.name if dev else '—'}"]
        lines += [f"{label}: {self.rows[key].value}" for key, label in ROWS]
        QGuiApplication.clipboard().setText("\n".join(lines))

    # ------------------------------------------------------------------ vista

    @Slot()
    def refresh(self) -> None:
        dev = self._state.active_device
        if dev is None:
            self.stack.setCurrentIndex(1)
            self.empty.set_texts("Sin equipos", "Registra un equipo en Equipos y conexiones.")
            self._buttons(False, False)
            return
        from komodo.ui.components.state_maps import session_pill

        self.os_label.setPixmap(KomodoIcons.os_icon(dev.os_kind.value).pixmap(26, 26))
        self.title_label.setText(f"Información de {dev.name}")
        self.sub_label.setText(f"{dev.ip}:{dev.port}")
        t, v, p = session_pill(self._state.get_session_state(dev.id))
        self.session_pill.set_status(t, v, p)
        authenticated = self._state.is_authenticated(dev.id)
        info = self._state.get_system_info(dev.id)

        if not authenticated:
            self.empty.set_texts(
                "Sin sesión", f"Conecta {dev.name} para consultar su nombre, sistema, procesador y memoria."
            )
            self.stack.setCurrentIndex(1)
        elif self._loading:
            self.stack.setCurrentIndex(2)
        elif info is None:
            self.empty.set_texts("Aún sin consultar", "Pulsa «Consultar» para obtener los datos reales del equipo.")
            self.stack.setCurrentIndex(1)
        else:
            self._fill(dev.id, info)
            if self.stack.currentIndex() != 0:
                self.stack.setCurrentIndex(0)
                animations.fade_in(self.stack.widget(0), animations.DURATION_ENTER)
        self._buttons(authenticated, info is not None)

    def _buttons(self, authenticated: bool, has_info: bool) -> None:
        has_id = self._ctl.has_identity()
        dev = self._state.active_device
        busy = bool(dev and self._ctl.is_busy(dev.id))
        self.query_btn.setEnabled(authenticated and has_id and not busy)
        self.query_btn.setToolTip(
            "" if (authenticated and has_id) else ("Identifícate primero." if not has_id else "Conecta el equipo primero.")
        )
        self.all_btn.setEnabled(self._state.authenticated_count > 0 and has_id)
        self.copy_btn.setEnabled(has_info)

    def _fill(self, device_id: str, info) -> None:
        def pick(value) -> str | None:
            return value if value and value != UNAVAILABLE else None

        ram = None
        ram_tip = ""
        if info.installed_ram_gib is not None:
            ram = f"{info.installed_ram_gib:.1f} GiB"
            if info.installed_ram_bytes:
                ram_tip = f"{info.installed_ram_bytes:,} bytes".replace(",", " ")
        cores = f"{info.cpu_cores}" if info.cpu_cores else None
        values = {
            "hostname": pick(info.hostname),
            "os_name": pick(info.os_name),
            "os_version": pick(info.os_version),
            "architecture": pick(info.architecture),
            "cpu_model": pick(info.cpu_model),
            "ram": ram,
            "board": pick(info.board_model),
            "cores": cores,
        }
        for key, row in self.rows.items():
            row.set_value(values[key], ram_tip if key == "ram" else "")
        # La memoria "instalada" en Linux proviene de MemTotal (memoria utilizable por el SO)
        dev = self._state.get_device(device_id)
        if dev is not None and dev.os_kind.value == "linux":
            self.rows["ram"].value_label.setToolTip(
                f"{ram_tip}\nEn Linux se toma de MemTotal: memoria utilizable por el sistema, ligeramente menor que la física."
            )
        meta = self._state.get_system_info_meta(device_id)
        if meta:
            clock = time.strftime("%H:%M:%S", time.localtime(meta[0]))
            self.footer.setText(f"Consultado a las {clock} · {meta[1]} ms · destino: {dev.name if dev else device_id}")


