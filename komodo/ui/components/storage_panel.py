"""Acción 11: capacidad, espacio usado y libre de cada unidad, con su ubicación."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, StrongBodyLabel

from komodo.adapters.base import VolumeInfo
from komodo.core.controller import AppController
from komodo.core.models import Device, OSKind
from komodo.ui.components.formatting import exact_bytes, fmt_bytes
from komodo.ui.components.metric_panel import MetricPanel
from komodo.ui.components.resource_meter import ResourceMeter
from komodo.ui.theme import tokens


class VolumeRow(QWidget):
    """Una unidad: ubicación bien visible, tipo, medidor y cifras en GiB."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 8)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.location = StrongBodyLabel("", self)
        self.kind = CaptionLabel("", self)
        self.kind.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        head.addWidget(self.location)
        head.addWidget(self.kind, 1)
        lay.addLayout(head)
        self.meter = ResourceMeter("Espacio usado", self)
        lay.addWidget(self.meter)
        self.figures = BodyLabel("", self)
        lay.addWidget(self.figures)

    def set_volume(self, vol: VolumeInfo, os_kind: OSKind, stale: bool) -> None:
        windows = os_kind == OSKind.WINDOWS
        self.location.setText(f"Unidad {vol.mount_point}" if windows else f"Montado en {vol.mount_point}")
        parts = [p for p in (vol.device, vol.fs_type, vol.kind) if p]
        self.kind.setText(" · ".join(parts))
        self.meter.set_value(vol.percent_used, f"{fmt_bytes(vol.used_bytes)} usados de {fmt_bytes(vol.total_bytes)}", stale)
        self.figures.setText(
            f"Capacidad {fmt_bytes(vol.total_bytes)}  ·  Usado {fmt_bytes(vol.used_bytes)}  ·  Libre {fmt_bytes(vol.free_bytes)}"
        )
        self.figures.setToolTip(
            f"Capacidad: {exact_bytes(vol.total_bytes)}\nUsado: {exact_bytes(vol.used_bytes)}\nLibre: {exact_bytes(vol.free_bytes)}"
        )

    def update_style(self) -> None:
        self.kind.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.meter.update_style()


class StoragePanel(MetricPanel):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(controller, 11, on_connect, "Conecta {name} para consultar sus unidades.", parent)
        self.toolbar.addStretch(1)
        self._rows: list[VolumeRow] = []
        self.count_label = QLabel("", self.body)
        self.count_label.hide()
        self.refresh()

    def run_query(self, device_id: str) -> None:
        self._ctl.query_storage(device_id)

    def render(self, device: Device, data: list[VolumeInfo]) -> None:
        stale = bool(self._state.get_metric_error(11, device.id))
        while len(self._rows) < len(data):
            row = VolumeRow(self.body)
            self._rows.append(row)
            self.body_layout.addWidget(row)
        for index, row in enumerate(self._rows):
            row.setVisible(index < len(data))
            if index < len(data):
                row.set_volume(data[index], device.os_kind, stale)

    def interpretation(self, device: Device) -> str:
        if device.os_kind == OSKind.WINDOWS:
            return (
                "Se listan las unidades locales y extraíbles (Win32_LogicalDisk). Libre = FreeSpace; usado = capacidad − libre. "
                "Cómo contrastarlo: `Get-PSDrive -PSProvider FileSystem` o Este equipo en el Explorador."
            )
        return (
            "Se listan los sistemas de archivos reales (se omiten tmpfs, devtmpfs y squashfs). Libre = columna «Available» de df "
            "(lo que puede usar un usuario; ext4 reserva ~5 % para root) y el % de uso sigue el criterio de df. "
            "Cómo contrastarlo: `df -h` o `lsblk -f`."
        )

    def update_style(self) -> None:
        super().update_style()
        for row in self._rows:
            row.update_style()
