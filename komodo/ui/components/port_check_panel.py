"""Acción 15: comprobar UN puerto TCP y distinguir abierto, rechazado o indeterminado."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    MessageBox,
    PrimaryPushButton,
    SimpleCardWidget,
    StrongBodyLabel,
)

from komodo.core.controller import AppController
from komodo.core.models import NetState
from komodo.core.validators import validate_port
from komodo.services.diagnostics_service import PortCheckResult
from komodo.ui.components.diagnostic_widgets import (
    DestinationPicker,
    HistoryTable,
    clock,
    history_caption,
    is_public_ip_literal,
)
from komodo.ui.components.info_row import InfoRow
from komodo.ui.components.port_edit import PortEdit
from komodo.ui.components.seconds_picker import SecondsPicker
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens

TIMEOUT_OPTIONS = [1, 2, 3, 5, 10]

# Cada estado lleva texto + variante (glifo y color los pone la píldora)
STATE_PILL: dict[NetState, tuple[str, str]] = {
    NetState.REACHABLE: ("Abierto", "success"),
    NetState.PORT_CLOSED: ("Cerrado", "warning"),
    NetState.NO_RESPONSE: ("Indeterminado", "neutral"),
    NetState.UNRESOLVED: ("Indeterminado", "neutral"),
}


def state_pill(state: NetState) -> tuple[str, str]:
    return STATE_PILL.get(state, ("Indeterminado", "neutral"))


class PortCheckPanel(QWidget):
    def __init__(self, controller: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctl = controller
        self._state = controller.state
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self._intro = CaptionLabel(
            "Se comprueba un único puerto TCP por vez, desde ESTA computadora, solo con un intento de conexión "
            "(sin enviar datos). Úsalo únicamente en equipos y puertos de tu laboratorio autorizados.",
            self,
        )
        self._intro.setWordWrap(True)
        root.addWidget(self._intro)

        form = QHBoxLayout()
        form.setSpacing(8)
        self.picker = DestinationPicker(self._state, self)
        self.port = PortEdit(self)
        self.port.setFixedWidth(90)
        self.timeout = SecondsPicker(TIMEOUT_OPTIONS, self)
        self.timeout.setValue(int(self._ctl.settings.port_check_timeout_s))
        self.timeout.setToolTip("Tiempo máximo de espera antes de declarar «Indeterminado».")
        self.timeout.valueChanged.connect(self._save_timeout)
        self.run_btn = PrimaryPushButton(FluentIcon.SEARCH, "Comprobar", self)
        self.run_btn.clicked.connect(self._on_run)
        form.addWidget(self.picker, 1)
        form.addWidget(CaptionLabel("Puerto", self))
        form.addWidget(self.port)
        form.addWidget(CaptionLabel("Espera", self))
        form.addWidget(self.timeout)
        form.addWidget(self.run_btn)
        root.addLayout(form)

        self.error_label = CaptionLabel("", self)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        self.card = SimpleCardWidget(self)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        head = QHBoxLayout()
        self.card_title = StrongBodyLabel("Último resultado", self.card)
        self.pill = StatusPill("Sin pruebas", "neutral", self.card)
        head.addWidget(self.card_title)
        head.addStretch(1)
        head.addWidget(self.pill)
        lay.addLayout(head)
        self.summary = BodyLabel("Aún no se ha comprobado ningún puerto en esta ejecución.", self.card)
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.rows: dict[str, InfoRow] = {}
        for key, label in (
            ("dest", "Destino"),
            ("ip", "IP resuelta"),
            ("latency", "Latencia de conexión"),
            ("timeout", "Espera máxima"),
            ("tech", "Detalle técnico"),
        ):
            row = InfoRow(label, self.card, mono=key in ("ip", "tech"))
            self.rows[key] = row
            lay.addWidget(row)
            row.hide()
        root.addWidget(self.card)

        root.addWidget(history_caption(self))
        self.history = HistoryTable(
            ["Hora", "Destino", "Puerto", "Resultado", "Latencia"],
            {0: 90, 2: 90, 3: 150, 4: 120}, 1, self,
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

    def _save_timeout(self, value: int) -> None:
        self._ctl.apply_settings(replace(self._ctl.settings, port_check_timeout_s=value))

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def _on_run(self) -> None:
        err = self.picker.validation_error()
        if not err:
            ok, msg = validate_port(self.port.value())
            err = "" if ok else msg
        self._show_error(err)
        if err:
            return
        host, port = self.picker.host(), self.port.value()
        if is_public_ip_literal(host):
            box = MessageBox(
                "Destino fuera del laboratorio",
                f"{host} es una dirección IP pública. Comprueba puertos solo en equipos que tengas "
                "autorización para probar. ¿Continuar?",
                self.window(),
            )
            box.yesButton.setText("Comprobar")
            box.cancelButton.setText("Cancelar")
            if not box.exec():
                return
        self._ctl.check_port(host, port, float(self.timeout.value()))

    @Slot(int, str, bool)
    def _on_busy(self, action_id: int, device_id: str, _busy: bool) -> None:
        if action_id == 15 and device_id == "local":
            self._update_buttons()

    def _update_buttons(self) -> None:
        busy = self._ctl.is_metric_busy(15, "local")
        self.run_btn.setEnabled(self._ctl.has_identity() and not busy)
        self.run_btn.setText("Comprobando…" if busy else "Comprobar")
        self.run_btn.setToolTip("" if self._ctl.has_identity() else "Identifícate primero para operar.")

    # ------------------------------------------------------------ vista

    @Slot()
    def refresh(self) -> None:
        items = self._state.diagnostics(15)
        rows: list[list[str]] = []
        for ts, op in items:
            res = op.result
            if not isinstance(res, PortCheckResult):
                continue
            latency = f"{res.latency_ms:g} ms" if res.latency_ms is not None else "—"
            rows.append([clock(ts), res.host, str(res.port), res.label, latency])
        self.history.set_rows(rows)
        for _ts, op in items:
            if isinstance(op.result, PortCheckResult):
                self._render(op.result)
                return

    def _render(self, res: PortCheckResult) -> None:
        text, variant = state_pill(res.state)
        self.pill.set_status(text, variant)
        self.summary.setText(res.summary)
        values = {
            "dest": f"{res.host}:{res.port}",
            "ip": res.resolved_ip,
            "latency": f"{res.latency_ms:g} ms" if res.latency_ms is not None else None,
            "timeout": f"{res.timeout_s:g} s",
            "tech": res.technical or None,
        }
        tips = {
            "latency": "Solo hay latencia cuando la conexión fue aceptada.",
            "ip": "No se llegó a resolver el nombre.",
        }
        for key, row in self.rows.items():
            row.show()
            row.set_value(values[key], tips.get(key, ""))

    def update_style(self) -> None:
        self._intro.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.error_label.setTextColor(tokens.LIGHT_PALETTE.error, tokens.DARK_PALETTE.error)
