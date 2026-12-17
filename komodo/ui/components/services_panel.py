"""Acciones 16 a 19: tabla de servicios y control (iniciar, detener, reiniciar) de los de práctica."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    SimpleCardWidget,
    StrongBodyLabel,
    TableView,
)

from komodo.adapters.base import ServiceInfo, ServiceList, ServiceState
from komodo.core.controller import AppController
from komodo.core.models import Device
from komodo.core.validators import validate_port
from komodo.services.service_admin_service import (
    ACTION_IDS,
    ACTION_TEXT,
    ActionOutcome,
    ServiceActionResult,
    describe_control,
)
from komodo.ui.components.diagnostic_widgets import HistoryTable, clock, history_caption
from komodo.ui.components.info_row import InfoRow
from komodo.ui.components.metric_panel import MetricPanel
from komodo.ui.components.port_edit import PortEdit
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens

COLUMNS = ["Servicio", "Estado", "Estado del sistema", "Arranque", "PID", "Descripción"]

# Texto con glifo + color: el estado nunca se comunica solo con color
STATE_TEXT = {
    ServiceState.ACTIVE: ("✔ Activo", "success"),
    ServiceState.INACTIVE: ("■ Detenido", "text_secondary"),
    ServiceState.FAILED: ("✖ Con fallo", "error"),
    ServiceState.TRANSITION: ("… En transición", "warning"),
    ServiceState.NOT_FOUND: ("— No instalado", "text_muted"),
    ServiceState.UNKNOWN: ("? Desconocido", "text_muted"),
}

OUTCOME_PILL: dict[ActionOutcome, tuple[str, str]] = {
    ActionOutcome.VERIFIED: ("Verificado", "success"),
    ActionOutcome.UNCHANGED: ("Sin cambios", "info"),
    ActionOutcome.NOT_REACHED: ("No verificado", "error"),
    ActionOutcome.UNVERIFIABLE: ("Sin comprobar", "warning"),
    ActionOutcome.DENIED: ("Sin permisos", "error"),
    ActionOutcome.NOT_FOUND: ("No instalado", "warning"),
}


class ServiceModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: list[ServiceInfo] = []
        self._practice: set[str] = set()

    def set_items(self, items: list[ServiceInfo], practice: list[str]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self._practice = {p.casefold() for p in practice}
        self.endResetModel()

    def item(self, row: int) -> ServiceInfo | None:
        return self._items[row] if 0 <= row < len(self._items) else None

    def is_practice(self, info: ServiceInfo) -> bool:
        return info.name.casefold() in self._practice

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        info, col = self._items[index.row()], index.column()
        text = {
            0: info.name + ("  · práctica" if self.is_practice(info) else ""),
            1: STATE_TEXT[info.state][0],
            2: info.state_raw or "—",
            3: info.start_mode or "—",
            4: str(info.pid) if info.pid else "—",
            5: info.display or "—",
        }[col]
        if role == Qt.ItemDataRole.DisplayRole:
            return text
        if role == Qt.ItemDataRole.ForegroundRole and col == 1:
            pal = tokens.current()
            return QBrush(QColor(getattr(pal, STATE_TEXT[info.state][1])))
        if role == Qt.ItemDataRole.ToolTipRole and col in (2, 5):
            return text
        return None


class ServicesPanel(MetricPanel):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(controller, 16, on_connect, "Conecta {name} para consultar sus servicios.", parent)
        self.toolbar.addStretch(1)

        self.model = ServiceModel(self)
        self.table = TableView(self.body)
        self.table.setModel(self.model)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(260)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 230), (1, 140), (2, 170), (3, 90), (4, 80)):
            self.table.setColumnWidth(col, width)
        self.table.clicked.connect(self._on_row_clicked)
        self.body_layout.addWidget(self.table)

        # --- Control de servicios de práctica (17 a 19)
        self.control_card = SimpleCardWidget(self.body)
        cl = QVBoxLayout(self.control_card)
        cl.setContentsMargins(16, 12, 16, 12)
        cl.setSpacing(8)
        self.control_title = StrongBodyLabel("Servicio de práctica", self.control_card)
        cl.addWidget(self.control_title)
        self.control_hint = CaptionLabel(
            "Solo se pueden controlar los servicios de práctica autorizados en Ajustes. El acceso remoto (SSH, WinRM, SMB) "
            "y los servicios básicos del sistema están protegidos y nunca se tocan.",
            self.control_card,
        )
        self.control_hint.setWordWrap(True)
        cl.addWidget(self.control_hint)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.service_combo = ComboBox(self.control_card)
        self.service_combo.setMinimumWidth(240)
        self.port_edit = PortEdit(self.control_card)
        self.port_edit.setText("")
        self.port_edit.setPlaceholderText("Opcional (18080)")
        self.port_edit.setFixedWidth(100)
        self.port_edit.setToolTip(
            "Puerto TCP asociado al servicio: tras la orden se comprueba desde esta computadora "
            "(abierto si inicia, cerrado si se detiene)."
        )
        self.start_btn = PrimaryPushButton(FluentIcon.PLAY, "Iniciar", self.control_card)
        self.stop_btn = PushButton(FluentIcon.PAUSE, "Detener", self.control_card)
        self.restart_btn = PushButton(FluentIcon.SYNC, "Reiniciar", self.control_card)
        row.addWidget(self.service_combo)
        row.addWidget(CaptionLabel("Puerto asociado", self.control_card))
        row.addWidget(self.port_edit)
        row.addStretch(1)
        row.addWidget(self.start_btn)
        row.addWidget(self.stop_btn)
        row.addWidget(self.restart_btn)
        cl.addLayout(row)
        self.error_label = CaptionLabel("", self.control_card)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        cl.addWidget(self.error_label)
        self._buttons = {"start": self.start_btn, "stop": self.stop_btn, "restart": self.restart_btn}
        for action, btn in self._buttons.items():
            btn.clicked.connect(lambda _=False, a=action: self._on_control(a))
        self.body_layout.addWidget(self.control_card)

        # --- Último resultado + historial de la ejecución
        self.result_card = SimpleCardWidget(self.body)
        rl = QVBoxLayout(self.result_card)
        rl.setContentsMargins(16, 12, 16, 12)
        rl.setSpacing(4)
        head = QHBoxLayout()
        self.result_title = StrongBodyLabel("Último resultado", self.result_card)
        self.result_pill = StatusPill("Sin órdenes", "neutral", self.result_card)
        head.addWidget(self.result_title)
        head.addStretch(1)
        head.addWidget(self.result_pill)
        rl.addLayout(head)
        self.verdict = BodyLabel("Aún no se ha enviado ninguna orden a este equipo en esta ejecución.", self.result_card)
        self.verdict.setWordWrap(True)
        rl.addWidget(self.verdict)
        self.rows: dict[str, InfoRow] = {}
        for key, label in (
            ("command", "Orden enviada"), ("exit", "Código de salida"), ("before", "Estado antes"),
            ("after", "Estado después"), ("trans", "Transición observada"), ("port", "Comprobación asociada"),
        ):
            r = InfoRow(label, self.result_card, mono=key in ("command", "trans"))
            r.hide()
            self.rows[key] = r
            rl.addWidget(r)
        self.body_layout.addWidget(self.result_card)
        self.body_layout.addWidget(history_caption(self.body))
        self.history = HistoryTable(
            ["Hora", "Acción", "Servicio", "Antes → después", "Resultado"],
            {0: 80, 1: 90, 2: 170, 4: 150}, 3, self.body,
        )
        self.body_layout.addWidget(self.history)

        self._state.diagnosticsChanged.connect(self._render_results)
        self._ctl.settingsChanged.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------------ consulta (16)

    def run_query(self, device_id: str) -> None:
        self._ctl.query_services(device_id)

    def render(self, device: Device, data: ServiceList) -> None:
        self.model.set_items(data.items, data.practice)
        names = self._ctl.authorized_services(device)
        current = self.service_combo.currentText()
        self.service_combo.blockSignals(True)
        self.service_combo.clear()
        for name in names:
            self.service_combo.addItem(name)
        if current in names:
            self.service_combo.setCurrentIndex(names.index(current))
        self.service_combo.blockSignals(False)
        self.control_hint.setVisible(True)
        self._render_results()
        self._update_controls()

    def interpretation(self, device: Device) -> str:
        data = self._state.get_metric(16, device.id)
        source = f"Fuente: {data.source}. " if data is not None and data.source else ""
        if device.os_kind.value == "windows":
            how = "Cómo contrastarlo: `Get-Service` o services.msc. El estado se pregunta por nombre, no por puerto."
        else:
            how = "Cómo contrastarlo: `systemctl status <servicio>`. El estado se pregunta por nombre, no por puerto."
        return source + how

    def _on_row_clicked(self, index: QModelIndex) -> None:
        info = self.model.item(index.row())
        if info is not None and self.model.is_practice(info):
            pos = self.service_combo.findText(info.name)
            if pos >= 0:
                self.service_combo.setCurrentIndex(pos)

    # ------------------------------------------------------------------ control (17 a 19)

    def _device(self) -> Device | None:
        return self._state.active_device

    def refresh(self) -> None:
        super().refresh()
        if hasattr(self, "_buttons"):  # el primer refresh de la base ocurre antes de crear los botones
            self._update_controls()

    def _on_busy(self, action_id: int, device_id: str, busy: bool) -> None:
        super()._on_busy(action_id, device_id, busy)
        if action_id in ACTION_IDS.values() and device_id == self._state.active_device_id:
            self._update_controls()

    def _update_controls(self) -> None:
        dev = self._device()
        # El puerto del servicio de práctica (TCP 18080 en el laboratorio) se propone solo, una vez por equipo
        if dev and dev.service_port and getattr(self, "_port_filled_for", None) != dev.id:
            self._port_filled_for = dev.id
            self.port_edit.setText(str(dev.service_port))
        ok = bool(
            dev and self._ctl.has_identity() and self._state.is_authenticated(dev.id)
            and self.service_combo.count() > 0 and not self._ctl.is_service_busy(dev.id)
        )
        busy = bool(dev and self._ctl.is_service_busy(dev.id))
        for btn in self._buttons.values():
            btn.setEnabled(ok)
        if self.service_combo.count() == 0:
            self.control_title.setText("Servicio de práctica: ninguno autorizado para este sistema")
            tip = "Agrega el nombre del servicio de práctica en Ajustes → Servicios."
        else:
            self.control_title.setText("Servicio de práctica" + (" — procesando la orden…" if busy else ""))
            tip = ""
        for btn in self._buttons.values():
            btn.setToolTip(tip or ("" if self._ctl.has_identity() else "Identifícate primero para operar."))

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def _on_control(self, action: str) -> None:
        dev = self._device()
        name = self.service_combo.currentText()
        if dev is None or not name or not self._state.is_authenticated(dev.id):
            return
        port: int | None = None
        if self.port_edit.text().strip():
            ok, msg = validate_port(self.port_edit.value())
            if not ok:
                self._show_error(msg)
                return
            port = self.port_edit.value()
        self._show_error("")
        command = describe_control(dev, action, name, self._ctl.settings.services_use_sudo)
        box = MessageBox(
            f"¿Confirmas {ACTION_TEXT[action]} el servicio?",
            f"Destino: {dev.name} ({dev.ip})\nServicio: {name}\nInstrucción real: {command}\n\n"
            "Después se volverá a consultar el estado real para verificar el resultado.",
            self.window(),
        )
        box.yesButton.setText(ACTION_TEXT[action].capitalize())
        box.cancelButton.setText("Cancelar")
        if box.exec():
            self._ctl.control_service(dev.id, action, name, port)

    # ------------------------------------------------------------------ resultado e historial

    def _results_for_device(self) -> list[tuple[float, object]]:
        dev = self._device()
        if dev is None:
            return []
        return [
            (ts, op) for ts, op in self._state.diagnostics()
            if op.action_id in ACTION_IDS.values() and op.target == dev.name
            and isinstance(op.result, ServiceActionResult)
        ]

    def _render_results(self) -> None:
        items = self._results_for_device()
        rows: list[list[str]] = []
        for ts, op in items:
            r: ServiceActionResult = op.result
            rows.append([
                clock(ts), ACTION_TEXT[r.action].capitalize(), r.name,
                f"{r.before.state_raw if r.before else '—'} → {r.after.state_raw if r.after else '—'}",
                OUTCOME_PILL[r.outcome][0],
            ])
        self.history.set_rows(rows)
        if not items:
            return
        data: ServiceActionResult = items[0][1].result
        text, variant = OUTCOME_PILL[data.outcome]
        self.result_pill.set_status(text, variant)
        self.result_title.setText(f"Último resultado: {ACTION_TEXT[data.action]} «{data.name}»")
        self.verdict.setText(data.verdict)
        trans = " → ".join(f"{label} ({secs:g} s)" for secs, label in data.transitions)
        port = None
        if data.port is not None:
            fit = "coherente" if data.port.consistent else "no confirma el estado"
            port = f"{data.port.host}:{data.port.port} → {data.port.label} ({fit})"
        values = {
            "command": data.command,
            "exit": str(data.exit_code) if data.exit_code is not None else None,
            "before": data.before.state_raw if data.before else None,
            "after": data.after.state_raw if data.after else None,
            "trans": trans or None,
            "port": port,
        }
        tips = {
            "exit": "No se envió ninguna orden: no hay código de salida.",
            "trans": "No hubo transición que observar.",
            "port": "No se pidió comprobar un puerto asociado.",
        }
        for key, row in self.rows.items():
            row.show()
            row.set_value(values[key], tips.get(key, ""))

    def update_style(self) -> None:
        super().update_style()
        sec = (tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.control_hint.setTextColor(*sec)
        self.error_label.setTextColor(tokens.LIGHT_PALETTE.error, tokens.DARK_PALETTE.error)
