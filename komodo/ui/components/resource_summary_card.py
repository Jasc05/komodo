"""Resumen de recursos de un equipo (Acción 2): CPU, RAM y almacenamiento reales."""

from __future__ import annotations

import time

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget, SubtitleLabel

from komodo.core.controller import AppController
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.resource_meter import ResourceMeter
from komodo.ui.components.state_maps import relative_time, session_pill
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens
from komodo.ui.theme.icons import KomodoIcons

GIB = 1024**3


class ResourceSummaryCard(CardWidget):
    def __init__(self, device_id: str, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.device_id = device_id
        self._ctl = controller
        self._state = controller.state
        self.setMinimumHeight(250)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.os_label = QLabel(self)
        self.os_label.setFixedSize(26, 26)
        self.name_label = SubtitleLabel("", self)
        self.session_pill = StatusPill("No autenticada", "neutral", self)
        head.addWidget(self.os_label)
        head.addWidget(self.name_label)
        head.addStretch(1)
        head.addWidget(self.session_pill)
        root.addLayout(head)

        self.stack = QStackedWidget(self)
        meters = QWidget(self.stack)
        mlay = QVBoxLayout(meters)
        mlay.setContentsMargins(0, 0, 0, 0)
        mlay.setSpacing(12)
        self.cpu_meter = ResourceMeter("CPU", meters)
        self.ram_meter = ResourceMeter("RAM", meters)
        self.disk_meter = ResourceMeter("Almacenamiento", meters)
        for m in (self.cpu_meter, self.ram_meter, self.disk_meter):
            mlay.addWidget(m)
        self.cpu_meter.setToolTip("Uso medio del procesador durante ~1 s de muestreo.")
        self.ram_meter.setToolTip(
            "RAM usada = total − disponible (MemAvailable en Linux, FreePhysicalMemory en Windows)."
        )
        self.disk_meter.setToolTip("Unidad principal del sistema.")
        self.empty = EmptyState(
            "Sin sesión",
            "Conecta este equipo para ver CPU, RAM y almacenamiento.",
            parent=self.stack,
            compact=True,
        )
        self.stack.addWidget(meters)
        self.stack.addWidget(self.empty)
        root.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        self.time_label = CaptionLabel("", self)
        self.time_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        self.stale_pill = StatusPill("Desactualizado", "warning", self)
        self.stale_pill.hide()
        foot.addWidget(self.time_label)
        foot.addStretch(1)
        foot.addWidget(self.stale_pill)
        root.addLayout(foot)

        self._state.resourcesChanged.connect(self._on_changed)
        self._state.sessionChanged.connect(self._on_changed)
        self._state.devicesChanged.connect(self.refresh)
        self._ctl.secondTick.connect(self._update_footer)
        self.refresh()

    @Slot(str)
    def _on_changed(self, device_id: str) -> None:
        if device_id == self.device_id:
            self.refresh()

    def refresh(self) -> None:
        dev = self._state.get_device(self.device_id)
        if dev is None:
            return
        self.name_label.setText(dev.name)
        self.os_label.setPixmap(KomodoIcons.os_icon(dev.os_kind.value).pixmap(22, 22))
        text, variant, pulse = session_pill(self._state.get_session_state(dev.id))
        self.session_pill.set_status(text, variant, pulse)

        res = self._state.get_resources(dev.id)
        if not self._state.is_authenticated(dev.id) or res is None:
            if self._state.is_authenticated(dev.id):
                self.empty.set_texts("Consultando recursos…", "Los primeros valores aparecerán en unos segundos.")
            else:
                self.empty.set_texts("Sin sesión", "Conecta este equipo para ver CPU, RAM y almacenamiento.")
            self.stack.setCurrentIndex(1)
            self.time_label.setText("")
            self.stale_pill.hide()
            return

        self.stack.setCurrentIndex(0)
        stale = self._is_stale()
        self.cpu_meter.set_value(res.cpu_percent, "Uso medio ~1 s", stale)
        if res.ram_total_b and res.ram_used_b is not None:
            self.ram_meter.set_value(
                res.ram_percent,
                f"{res.ram_used_b / GIB:.1f} GiB de {res.ram_total_b / GIB:.1f} GiB",
                stale,
            )
        else:
            self.ram_meter.set_value(None, "No disponible")
        if res.disks:
            d = res.disks[0]
            self.disk_meter.set_value(
                d.percent_used, f"{d.mount_point} · {d.used_gib:.1f} GiB de {d.total_gib:.1f} GiB", stale
            )
        else:
            self.disk_meter.set_value(None, "No disponible")
        self._update_footer()

    def _is_stale(self) -> bool:
        ts = self._state.get_resources_at(self.device_id)
        if ts is None:
            return False
        interval = max(5, int(self._ctl.settings.resource_interval_s))
        return bool(self._state.get_resource_error(self.device_id)) or (time.time() - ts) > 2 * interval + 5

    @Slot()
    def _update_footer(self) -> None:
        ts = self._state.get_resources_at(self.device_id)
        if ts is None or self.stack.currentIndex() != 0:
            return
        clock = time.strftime("%H:%M:%S", time.localtime(ts))
        self.time_label.setText(f"Consultado a las {clock} ({relative_time(time.time() - ts)})")
        stale = self._is_stale()
        self.stale_pill.setVisible(stale)
        if stale:
            err = self._state.get_resource_error(self.device_id)
            self.stale_pill.setToolTip(err or "Hace tiempo que no se actualiza este dato.")
        self.cpu_meter.bar.dimmed = stale
        self.ram_meter.bar.dimmed = stale
        self.disk_meter.bar.dimmed = stale
        for m in (self.cpu_meter, self.ram_meter, self.disk_meter):
            m.bar.update()

