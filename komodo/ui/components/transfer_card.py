"""Tarjeta de transferencia (acciones 22 y 23): los indicadores del enunciado, siempre con unidades."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    ProgressBar,
    PushButton,
    SimpleCardWidget,
    StrongBodyLabel,
)

from komodo.services.file_models import TransferResult
from komodo.services.transfer_metrics import (
    TransferMonitor,
    TransferSnapshot,
    TransferState,
    format_bytes,
    format_duration,
    format_rate,
)
from komodo.ui.components.status_pill import StatusPill

# Estado con texto; la píldora añade su propio icono y color (nunca solo color)
STATE_PILL = {
    TransferState.CONNECTING: ("Conectando", "info", True),
    TransferState.TRANSFERRING: ("Transfiriendo", "info", True),
    TransferState.VERIFYING: ("Verificando", "warning", True),
    TransferState.COMPLETED: ("Completado", "success", False),
    TransferState.CANCELLED: ("Cancelado", "warning", False),
    TransferState.ERROR: ("Error", "error", False),
}
ROWS = ["Origen", "Destino", "Progreso", "Velocidad actual", "Velocidad promedio", "Tiempo transcurrido",
        "Tiempo restante", "Verificación", "Tiempos separados"]


class TransferCard(SimpleCardWidget):
    """Muestra una transferencia en curso o la última terminada. Lee un `TransferMonitor` cada 250 ms."""

    cancelRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._monitor: TransferMonitor | None = None
        self._direction = "send"
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)
        head = QHBoxLayout()
        self.title = StrongBodyLabel("Transferencia", self)
        self.pill = StatusPill("Sin transferencia", "neutral", self)
        self.cancel_btn = PushButton(FluentIcon.CANCEL, "Cancelar", self)
        self.cancel_btn.clicked.connect(self.cancelRequested.emit)
        head.addWidget(self.title, 1)
        head.addWidget(self.pill)
        head.addWidget(self.cancel_btn)
        root.addLayout(head)
        self.bar = ProgressBar(self)
        self.bar.setRange(0, 1000)
        root.addWidget(self.bar)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        self.values: dict[str, BodyLabel] = {}
        for i, name in enumerate(ROWS):
            label = CaptionLabel(name, self)
            value = BodyLabel("—", self)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(label, i, 0)
            grid.addWidget(value, i, 1)
            self.values[name] = value
        root.addLayout(grid)
        self.note = CaptionLabel("MB/s = millones de bytes por segundo (1 MB = 1 000 000 bytes).", self)
        self.note.setWordWrap(True)
        root.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.update_view)
        self.cancel_btn.hide()
        self.hide()

    # ------------------------------------------------------------------ control

    def attach(self, monitor: TransferMonitor, direction: str) -> None:
        self._monitor, self._direction = monitor, direction
        self.title.setText("Enviando archivo" if direction == "send" else "Descargando archivo")
        for value in self.values.values():
            value.setText("—")
        self.show()
        self.cancel_btn.show()
        self.cancel_btn.setEnabled(True)
        self.timer.start()
        self.update_view()

    def finish(self, result: TransferResult | None) -> None:
        """Última lectura del monitor y resumen final (sumas y tiempos separados)."""
        self.timer.stop()
        self.cancel_btn.hide()
        self.update_view()
        if result is None or self._monitor is None:
            return
        if result.sha_source:
            same = result.sha_source == result.sha_destination
            text = (f"{'✔ Las sumas SHA-256 coinciden' if same else '✖ Las sumas SHA-256 NO coinciden'}\n"
                    f"Origen: {result.sha_source}\nDestino: {result.sha_destination or 'no calculada'}")
        else:
            text = "No se llegó a comparar (la transferencia no terminó)."
        self.values["Verificación"].setText(text)
        self.values["Tiempos separados"].setText(
            f"Preparación {format_duration(result.connect_s)} · transferencia {format_duration(result.transfer_s)}"
            f" · verificación {format_duration(result.verify_s)}")

    # ------------------------------------------------------------------ vista

    def update_view(self) -> None:
        if self._monitor is None:
            return
        snap = self._monitor.snapshot()
        self._render(snap)

    def _render(self, snap: TransferSnapshot) -> None:
        mon = self._monitor
        assert mon is not None
        text, variant, pulsing = STATE_PILL[snap.state]
        self.pill.set_status(text, variant, pulsing)
        self.title.setText(f"{'Enviando' if self._direction == 'send' else 'Descargando'}: {mon.file_name or '…'}")
        self.values["Origen"].setText(mon.source or "—")
        self.values["Destino"].setText(mon.destination or "—")
        if snap.percent is None:
            self.bar.setValue(0)
            self.values["Progreso"].setText(f"{format_bytes(snap.done_bytes)} (total aún no conocido)")
        else:
            self.bar.setValue(int(snap.percent * 10))
            self.values["Progreso"].setText(
                f"{format_bytes(snap.done_bytes)} de {format_bytes(snap.total_bytes)} · {snap.percent:.1f} %")
        self.values["Velocidad actual"].setText(format_rate(snap.speed_now_bps))
        self.values["Velocidad promedio"].setText(format_rate(snap.speed_avg_bps))
        self.values["Tiempo transcurrido"].setText(format_duration(snap.elapsed_s))
        self.values["Tiempo restante"].setText(
            format_duration(snap.eta_s) if snap.state in (TransferState.TRANSFERRING, TransferState.COMPLETED)
            else "—")
        if snap.state == TransferState.VERIFYING:
            self.values["Verificación"].setText("Calculando y comparando la suma SHA-256 en el equipo…")
        elif snap.state == TransferState.CONNECTING:
            self.values["Verificación"].setText("Pendiente")
        if mon.message and snap.state in (TransferState.ERROR, TransferState.CANCELLED):
            self.values["Verificación"].setText(mon.message)
        self.values["Tiempos separados"].setText(
            f"Preparación {format_duration(snap.connect_s)} · transferencia {format_duration(snap.elapsed_s)}"
            f" · verificación {format_duration(snap.verify_s)}")
