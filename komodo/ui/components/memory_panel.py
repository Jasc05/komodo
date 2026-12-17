"""Acción 10: memoria RAM total, usada y disponible con unidades consistentes (GiB)."""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from komodo.adapters.base import MemoryReading
from komodo.core.controller import AppController
from komodo.core.models import Device, OSKind
from komodo.ui.components.formatting import exact_bytes, fmt_bytes
from komodo.ui.components.info_row import InfoRow
from komodo.ui.components.metric_panel import MetricPanel
from komodo.ui.components.resource_meter import ResourceMeter


class MemoryPanel(MetricPanel):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(controller, 10, on_connect, "Conecta {name} para consultar su memoria.", parent)
        self.toolbar.addStretch(1)
        self.meter = ResourceMeter("Memoria usada (total − disponible)", self.body)
        self.body_layout.addWidget(self.meter)
        self.rows: dict[str, InfoRow] = {}
        for key, label in (
            ("total", "Total"),
            ("used", "Usada"),
            ("available", "Disponible"),
            ("free", "Libre (sin uso)"),
            ("cache", "Búfer + caché"),
            ("swap", "Swap / paginación"),
        ):
            row = InfoRow(label, self.body)
            self.rows[key] = row
            self.body_layout.addWidget(row)
        self.refresh()

    def run_query(self, device_id: str) -> None:
        self._ctl.query_memory(device_id)

    def render(self, device: Device, data: MemoryReading) -> None:
        stale = bool(self._state.get_metric_error(10, device.id))
        detail = (
            f"{fmt_bytes(data.used_b)} de {fmt_bytes(data.total_b)}" if data.used_b is not None else "Disponible: sin dato"
        )
        self.meter.set_value(data.percent_used, detail, stale)

        def put(key: str, value: int | None, note: str = "") -> None:
            tip = exact_bytes(value) + (f"\n{note}" if note else "")
            self.rows[key].set_value(fmt_bytes(value) if value is not None else None, tip.strip())

        put("total", data.total_b, "Memoria visible para el sistema operativo.")
        put("used", data.used_b, "Usada = total − disponible.")
        put("available", data.available_b, data.available_source)
        put("free", data.free_b)
        put("cache", data.cache_b)
        swap = None
        if data.swap_total_b is not None:
            swap = f"{fmt_bytes(data.swap_used_b)} usados de {fmt_bytes(data.swap_total_b)}"
        label = "Archivo de paginación" if device.os_kind == OSKind.WINDOWS else "Memoria de intercambio (swap)"
        self.rows["swap"].set_value(swap, label if swap else "El equipo no tiene swap o no se pudo consultar.")
        self.rows["cache"].setVisible(device.os_kind != OSKind.WINDOWS)
        self.rows["free"].setVisible(True)

    def interpretation(self, device: Device) -> str:
        data = self._state.get_metric(10, device.id)
        meaning = data.available_source if data is not None and data.available_source else ""
        if data is not None and data.available_is_estimate:
            meaning += " (estimada)"
        if device.os_kind == OSKind.WINDOWS:
            how = "Cómo contrastarlo: `Get-CimInstance Win32_OperatingSystem | Select TotalVisibleMemorySize,FreePhysicalMemory` (en KB)."
        else:
            how = "Cómo contrastarlo: `free -b` (columnas total, used y available, en bytes) o `grep Mem /proc/meminfo`."
        return f"Qué significa «disponible»: {meaning} {how}".strip()
