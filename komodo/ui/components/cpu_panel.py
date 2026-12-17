"""Acción 9: uso de CPU con ventana definida, variación en el tiempo y actualización opcional."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QTimer, Slot
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, SwitchButton

from komodo.adapters.base import CpuReading
from komodo.core.controller import AppController
from komodo.core.models import Device, OSKind
from komodo.ui.components.formatting import fmt_percent
from komodo.ui.components.metric_panel import MetricPanel
from komodo.ui.components.resource_meter import ResourceMeter, UsageBar
from komodo.ui.components.seconds_picker import SecondsPicker
from komodo.ui.components.sparkline import Sparkline
from komodo.ui.theme import tokens

WINDOW_OPTIONS = [1, 2, 3, 5, 10]


class CpuPanel(MetricPanel):
    """Medición de CPU: porcentaje, lecturas de 1 s, gráfica de variación y núcleos."""

    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(controller, 9, on_connect, "Conecta {name} para medir su uso de CPU.", parent)
        self.query_btn.setText("Medir ahora")

        # Controles propios: ventana de medición y actualización automática
        self.toolbar.addWidget(CaptionLabel("Ventana de medición", self))
        self.window_picker = SecondsPicker(WINDOW_OPTIONS, self)
        self.window_picker.setValue(self._ctl.settings.cpu_window_s)
        self.window_picker.valueChanged.connect(self._on_window_changed)
        self.window_picker.setToolTip("La CPU se mide durante este tiempo; el resultado es el promedio de la ventana.")
        self.toolbar.addWidget(self.window_picker)
        self.auto_switch = SwitchButton(self)
        self.auto_switch.setOnText("Actualización automática")
        self.auto_switch.setOffText("Actualización automática")
        self.auto_switch.checkedChanged.connect(self._on_auto_toggled)
        self.toolbar.addSpacing(12)
        self.toolbar.addWidget(self.auto_switch)
        self.toolbar.addStretch(1)

        # Cuerpo: cifra grande + barra
        head = QHBoxLayout()
        head.setSpacing(16)
        self.big_value = QLabel("—", self.body)
        self.meter = ResourceMeter("Uso de CPU (promedio de la ventana)", self.body)
        head.addWidget(self.big_value)
        head.addWidget(self.meter, 1)
        self.body_layout.addLayout(head)

        self.chart_title = CaptionLabel("", self.body)
        self.sparkline = Sparkline(self.body)
        self.samples_label = CaptionLabel("", self.body)
        self.body_layout.addWidget(self.chart_title)
        self.body_layout.addWidget(self.sparkline)
        self.body_layout.addWidget(self.samples_label)

        self.cores_title = BodyLabel("Por núcleo", self.body)
        self.cores_widget = QWidget(self.body)
        self.cores_grid = QGridLayout(self.cores_widget)
        self.cores_grid.setContentsMargins(0, 0, 0, 0)
        self.cores_grid.setHorizontalSpacing(24)
        self.cores_grid.setVerticalSpacing(6)
        self._core_bars: list[tuple[CaptionLabel, UsageBar, CaptionLabel]] = []
        self.body_layout.addWidget(self.cores_title)
        self.body_layout.addWidget(self.cores_widget)

        self.extra_label = CaptionLabel("", self.body)
        self.extra_label.setWordWrap(True)
        self.body_layout.addWidget(self.extra_label)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._auto_tick)
        self.update_style()
        self.refresh()

    # ------------------------------------------------------------ consulta

    def run_query(self, device_id: str) -> None:
        self._ctl.query_cpu(device_id, self.window_picker.value())

    def _on_window_changed(self, value: int) -> None:
        self._ctl.apply_settings(replace(self._ctl.settings, cpu_window_s=value))
        if self.auto_switch.isChecked():
            self._timer.start(self._interval_ms())

    def _interval_ms(self) -> int:
        return (self.window_picker.value() + 1) * 1000

    @Slot(bool)
    def _on_auto_toggled(self, checked: bool) -> None:
        if checked:
            self._timer.start(self._interval_ms())
            self._auto_tick()
        else:
            self._timer.stop()

    @Slot()
    def _auto_tick(self) -> None:
        """Medición periódica: solo si el panel se ve, hay sesión y no hay otra medición en curso."""
        dev_id = self._state.active_device_id
        if dev_id and self.isVisible():
            self._ctl.query_cpu(dev_id, self.window_picker.value(), silent=True)

    # ------------------------------------------------------------ vista

    def render(self, device: Device, data: CpuReading) -> None:
        stale = bool(self._state.get_metric_error(9, device.id))
        pal = tokens.current()
        self.big_value.setText(fmt_percent(data.percent) if data.percent is not None else "—")
        self.big_value.setStyleSheet(f"font-size: 36px; font-weight: 700; color: {pal.text_primary};")
        window = f"{data.window_s} s"
        self.meter.set_value(data.percent, f"Medido durante {window} · {data.collected_at}", stale)
        history = self._state.cpu_history(device.id)
        self.sparkline.set_values(history)
        self.chart_title.setText(f"Variación: últimas {len(history)} mediciones (eje fijo 0–100 %)")
        if data.samples:
            joined = " · ".join(f"{v:.1f} %" for v in data.samples)
            self.samples_label.setText(f"Lecturas de 1 s dentro de la ventana: {joined}")
        else:
            self.samples_label.setText("")
        self._render_cores(data)
        extra = []
        if data.logical_cores:
            extra.append(f"Núcleos lógicos: {data.logical_cores}")
        if data.load_avg:
            a, b, c = data.load_avg
            extra.append(f"Carga media del sistema (1/5/15 min): {a:.2f} / {b:.2f} / {c:.2f}")
        self.extra_label.setText(" · ".join(extra))

    def _render_cores(self, data: CpuReading) -> None:
        count = len(data.per_core)
        self.cores_title.setVisible(count > 0)
        self.cores_widget.setVisible(count > 0)
        while len(self._core_bars) < count:
            label, value = CaptionLabel("", self.cores_widget), CaptionLabel("", self.cores_widget)
            bar = UsageBar(self.cores_widget)
            index = len(self._core_bars)
            row, col = divmod(index, 2)
            cell = QHBoxLayout()
            cell.setSpacing(8)
            label.setFixedWidth(52)
            value.setFixedWidth(52)
            cell.addWidget(label)
            cell.addWidget(bar, 1)
            cell.addWidget(value)
            self.cores_grid.addLayout(cell, row, col)
            self._core_bars.append((label, bar, value))
        for index, (label, bar, value) in enumerate(self._core_bars):
            visible = index < count
            for w in (label, bar, value):
                w.setVisible(visible)
            if visible:
                pct = data.per_core[index]
                label.setText(f"Núcleo {index}")
                value.setText(f"{pct:.0f} %")
                bar.value = pct
                bar.color = self.meter._level(pct)[1]
                bar.update()

    def interpretation(self, device: Device) -> str:
        data = self._state.get_metric(9, device.id)
        source = f"Fuente: {data.source}. " if data is not None and data.source else ""
        what = (
            "Qué representa: el porcentaje de tiempo que el procesador estuvo ocupado durante la ventana "
            "de medición (un promedio, no un instante). "
        )
        if device.os_kind == OSKind.WINDOWS:
            how = (
                "Cómo contrastarlo: Administrador de tareas → Rendimiento → CPU, o en PowerShell "
                "`Get-CimInstance Win32_Processor | Select LoadPercentage`. Para generar carga: "
                "`1..4 | % { Start-Job { while($true){} } }` (y `Get-Job | Stop-Job` para detenerla)."
            )
        else:
            how = (
                "Cómo contrastarlo: `top` (100 − «id») o `vmstat 1 5`. Para generar carga: "
                "`yes > /dev/null &` y luego `kill %1`; la gráfica debe subir y volver a bajar."
            )
        return what + source + how

    def update_style(self) -> None:
        super().update_style()
        for lbl in (self.chart_title, self.samples_label, self.extra_label):
            lbl.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
