"""Acción 14: probar conectividad desde esta computadora hacia un destino de la red."""

from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    PrimaryPushButton,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
)

from komodo.core.controller import AppController
from komodo.services.diagnostics_service import ConnectivityResult, Outcome
from komodo.ui.components.diagnostic_widgets import (
    DestinationPicker,
    HistoryTable,
    clock,
    history_caption,
)
from komodo.ui.components.info_row import InfoRow
from komodo.ui.components.port_edit import PortEdit
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens

# (texto, variante) de la píldora según el hallazgo; nunca solo color: lleva texto y glifo
OUTCOME_PILL: dict[Outcome, tuple[str, str]] = {
    Outcome.RESPONDS: ("Responde", "success"),
    Outcome.PARTIAL: ("Respuesta parcial", "warning"),
    Outcome.NO_RESPONSE: ("Sin respuesta", "error"),
    Outcome.REFUSED: ("Puerto rechazado", "warning"),
    Outcome.UNRESOLVED: ("No se resuelve", "warning"),
    Outcome.ERROR: ("No se pudo probar", "error"),
}


def fmt_ms_value(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f} ms"


class ConnectivityPanel(QWidget):
    """Formulario (destino + método) + tarjeta con el último resultado + historial."""

    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        intro = CaptionLabel(
            "La prueba se hace desde ESTA computadora hacia el destino elegido. "
            "«Sin respuesta» no significa que el equipo esté apagado: solo que no contestó en el plazo.",
            self,
        )
        intro.setWordWrap(True)
        self._intro = intro
        root.addWidget(intro)

        form = QHBoxLayout()
        form.setSpacing(8)
        self.picker = DestinationPicker(self._state, self)
        self.method = SegmentedWidget(self)
        self.method.addItem("ICMP", "Ping (ICMP)", onClick=self._on_method)
        self.method.addItem("TCP", "Conexión TCP", onClick=self._on_method)
        self.method.setCurrentItem("ICMP")
        self.port = PortEdit(self)
        self.port.setFixedWidth(90)
        self.port.setVisible(False)
        self.run_btn = PrimaryPushButton(FluentIcon.SEND, "Probar", self)
        self.run_btn.clicked.connect(self._on_run)
        form.addWidget(self.picker, 1)
        form.addWidget(self.method)
        form.addWidget(self.port)
        form.addWidget(self.run_btn)
        root.addLayout(form)

        self.error_label = CaptionLabel("", self)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        self.card = SimpleCardWidget(self)
        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(16, 12, 16, 12)
        card_lay.setSpacing(4)
        head = QHBoxLayout()
        self.card_title = StrongBodyLabel("Último resultado", self.card)
        self.pill = StatusPill("Sin pruebas", "neutral", self.card)
        head.addWidget(self.card_title)
        head.addStretch(1)
        head.addWidget(self.pill)
        card_lay.addLayout(head)
        self.summary = BodyLabel("Aún no se ha hecho ninguna prueba en esta ejecución.", self.card)
        self.summary.setWordWrap(True)
        card_lay.addWidget(self.summary)
        self.rows: dict[str, InfoRow] = {}
        for key, label in (
            ("method", "Método"),
            ("dest", "Destino"),
            ("ip", "IP resuelta"),
            ("packets", "Enviados / recibidos"),
            ("loss", "Pérdida"),
            ("times", "Tiempo (mín / prom / máx)"),
            ("cmd", "Comando realizado"),
        ):
            row = InfoRow(label, self.card, mono=key in ("cmd", "ip"))
            self.rows[key] = row
            card_lay.addWidget(row)
            row.hide()
        root.addWidget(self.card)

        root.addWidget(history_caption(self))
        self.history = HistoryTable(
            ["Hora", "Método", "Destino", "Resultado", "Tiempo medio"],
            {0: 90, 1: 80, 3: 190, 4: 120}, 2, self,
        )
        root.addWidget(self.history)

        self._state.diagnosticsChanged.connect(self.refresh)
        self._ctl.metricBusyChanged.connect(self._on_busy)
        self._state.identityChanged.connect(self._update_buttons)
        self.picker.changed.connect(self._update_buttons)
        self.update_style()
        self.refresh()
        self._update_buttons()

    # ------------------------------------------------------------ acciones

    def _use_tcp(self) -> bool:
        return self.method.currentRouteKey() == "TCP"

    def _on_method(self) -> None:
        self.port.setVisible(self._use_tcp())
        self._show_error("")

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def _on_run(self) -> None:
        err = self.picker.validation_error()
        if not err and self._use_tcp():
            from komodo.core.validators import validate_port

            ok, msg = validate_port(self.port.value())
            err = "" if ok else msg
        self._show_error(err)
        if err:
            return
        host = self.picker.host()
        port = self.port.value() if self._use_tcp() else None
        self._ctl.test_connectivity(host, "TCP" if self._use_tcp() else "ICMP", port)

    @Slot(int, str, bool)
    def _on_busy(self, action_id: int, device_id: str, _busy: bool) -> None:
        if action_id == 14 and device_id == "local":
            self._update_buttons()

    def _update_buttons(self) -> None:
        busy = self._ctl.is_metric_busy(14, "local")
        self.run_btn.setEnabled(self._ctl.has_identity() and not busy)
        self.run_btn.setText("Probando…" if busy else "Probar")
        self.run_btn.setToolTip("" if self._ctl.has_identity() else "Identifícate primero para operar.")

    # ------------------------------------------------------------ vista

    @Slot()
    def refresh(self) -> None:
        items = self._state.diagnostics(14)
        rows: list[list[str]] = []
        for ts, op in items:
            res = op.result
            if not isinstance(res, ConnectivityResult):
                continue
            text, _ = OUTCOME_PILL[res.outcome]
            dest = f"{res.host}:{res.port}" if res.port else res.host
            rows.append([clock(ts), res.method, dest, text, fmt_ms_value(res.avg_ms)])
        self.history.set_rows(rows)
        for _ts, op in items:
            if isinstance(op.result, ConnectivityResult):
                self._render(op.result)
                return

    def _render(self, res: ConnectivityResult) -> None:
        text, variant = OUTCOME_PILL[res.outcome]
        self.pill.set_status(text, variant)
        self.summary.setText(res.summary)
        dest = f"{res.host}:{res.port}" if res.port else res.host
        sub = "Windows informa «<1 ms»: se registra como 1 ms (es un máximo, no un valor exacto)." if res.sub_ms_replies else ""
        values = {
            "method": "Ping del sistema (ICMP)" if res.method == "ICMP" else "Conexión TCP al puerto indicado",
            "dest": dest,
            "ip": res.resolved_ip,
            "packets": f"{res.sent} / {res.received}" if res.sent else None,
            "loss": f"{res.loss_percent:g} %" if res.loss_percent is not None else None,
            "times": (
                f"{res.min_ms:.2f} / {res.avg_ms:.2f} / {res.max_ms:.2f} ms" if res.times_ms else None
            ),
            "cmd": res.command or None,
        }
        for key, row in self.rows.items():
            row.show()
            tip = sub if key == "times" and sub else ""
            row.set_value(values[key], tip or ("Sin respuestas: no hay tiempos que medir." if key == "times" else ""))

    def update_style(self) -> None:
        sec = (tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self._intro.setTextColor(*sec)
        self.error_label.setTextColor(tokens.LIGHT_PALETTE.error, tokens.DARK_PALETTE.error)
