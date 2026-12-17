"""Panel base para las consultas por equipo de las acciones 9 a 13.

Resuelve lo común: estados (sin sesión, sin consultar, cargando, datos), botón «Consultar»,
pie con hora y duración, aviso «Desactualizado» y texto de interpretación. Cada acción solo
dibuja sus datos (`render`) y dice qué consulta lanzar (`run_query`).
"""

from __future__ import annotations

import time

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon, PrimaryPushButton

from komodo.core.controller import AppController
from komodo.core.models import Device
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.skeleton import SkeletonList
from komodo.ui.components.state_maps import relative_time
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import animations, tokens


class MetricPanel(QWidget):
    """Plantilla de panel: subclases implementan `run_query`, `render` y `interpretation`."""

    def __init__(
        self,
        controller: AppController,
        action_id: int,
        on_connect,
        waiting_text: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.action_id = action_id
        self._ctl = controller
        self._state = controller.state
        self._waiting_text = waiting_text

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        # Barra de herramientas: el botón principal y los controles propios de cada panel
        self.toolbar = QHBoxLayout()
        self.toolbar.setSpacing(8)
        self.query_btn = PrimaryPushButton(FluentIcon.SYNC, "Consultar", self)
        self.query_btn.clicked.connect(self._on_query_clicked)
        self.toolbar.addWidget(self.query_btn)
        root.addLayout(self.toolbar)

        # 0 datos · 1 vacío · 2 cargando
        self.stack = QStackedWidget(self)
        self.body = QWidget(self.stack)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(12)
        self.empty = EmptyState("Sin sesión", waiting_text, "Ir a conectar", self.stack)
        self.empty.actionClicked.connect(on_connect)
        self.skeleton = SkeletonList(5, self.stack)
        self.stack.addWidget(self.body)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.skeleton)
        root.addWidget(self.stack)

        # Pie: cuándo y cuánto tardó; «Desactualizado» si la última consulta falló
        foot = QHBoxLayout()
        self.time_label = CaptionLabel("", self)
        self.time_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        self.stale_pill = StatusPill("Desactualizado", "warning", self)
        self.stale_pill.hide()
        foot.addWidget(self.time_label)
        foot.addStretch(1)
        foot.addWidget(self.stale_pill)
        root.addLayout(foot)

        # Texto de interpretación (qué representa el dato y cómo contrastarlo)
        self.note_label = CaptionLabel("", self)
        self.note_label.setWordWrap(True)
        self.note_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        root.addWidget(self.note_label)

        self._state.metricChanged.connect(self._on_metric)
        self._state.activeDeviceChanged.connect(self._on_device)
        self._state.sessionChanged.connect(self._on_device)
        self._state.identityChanged.connect(self.refresh)
        self._state.devicesChanged.connect(self.refresh)
        self._ctl.metricBusyChanged.connect(self._on_busy)
        self._ctl.secondTick.connect(self._update_footer)

    # ------------------------------------------------------------ a implementar en cada panel

    def run_query(self, device_id: str) -> None:
        """Lanza la consulta de esta acción en el controlador."""
        raise NotImplementedError

    def render(self, device: Device, data) -> None:
        """Dibuja los datos recibidos dentro de `self.body_layout`."""
        raise NotImplementedError

    def interpretation(self, device: Device) -> str:
        """Texto «qué representa / cómo contrastarlo», específico del sistema del equipo."""
        return ""

    # ------------------------------------------------------------ eventos

    @Slot(int, str)
    def _on_metric(self, action_id: int, device_id: str) -> None:
        if action_id == self.action_id and device_id == self._state.active_device_id:
            self.refresh()

    @Slot(str)
    def _on_device(self, _device_id: str) -> None:
        self.refresh()

    @Slot(int, str, bool)
    def _on_busy(self, action_id: int, device_id: str, _busy: bool) -> None:
        if action_id == self.action_id and device_id == self._state.active_device_id:
            self.refresh()

    def _on_query_clicked(self) -> None:
        if self._state.active_device_id:
            self.run_query(self._state.active_device_id)

    # ------------------------------------------------------------ vista

    def is_loading(self) -> bool:
        dev_id = self._state.active_device_id
        return bool(dev_id and self._ctl.is_metric_busy(self.action_id, dev_id))

    def _show_connect_button(self, visible: bool) -> None:
        """«Ir a conectar» solo se ofrece cuando falta la sesión o el equipo."""
        if self.empty.button is not None:
            self.empty.button.setVisible(visible)

    @Slot()
    def refresh(self) -> None:
        dev = self._state.active_device
        if dev is None:
            self.empty.set_texts("Sin equipos", "Registra un equipo en Equipos y conexiones.")
            self._show_connect_button(True)
            self.stack.setCurrentIndex(1)
            self._set_buttons(False)
            self._clear_footer()
            return
        authenticated = self._state.is_authenticated(dev.id)
        data = self._state.get_metric(self.action_id, dev.id)
        self._set_buttons(authenticated)

        if not authenticated:
            self.empty.set_texts("Sin sesión", self._waiting_text.format(name=dev.name))
            self._show_connect_button(True)
            self.stack.setCurrentIndex(1)
            self._clear_footer()
            return
        if data is None:
            if self.is_loading():
                self.stack.setCurrentIndex(2)
            else:
                self.empty.set_texts("Aún sin consultar", "Pulsa «Consultar» para obtener los datos reales del equipo.")
                self._show_connect_button(False)   # ya hay sesión: no tiene sentido «Ir a conectar»
                self.stack.setCurrentIndex(1)
            self._clear_footer()
            return

        self.render(dev, data)
        self.note_label.setText(self.interpretation(dev))
        if self.stack.currentIndex() != 0:
            self.stack.setCurrentIndex(0)
            animations.fade_in(self.body, animations.DURATION_ENTER)
        self._update_footer()

    def _set_buttons(self, authenticated: bool) -> None:
        has_id = self._ctl.has_identity()
        self.query_btn.setEnabled(authenticated and has_id and not self.is_loading())
        if not has_id:
            self.query_btn.setToolTip("Identifícate primero para operar.")
        elif not authenticated:
            self.query_btn.setToolTip("Conecta el equipo primero.")
        else:
            self.query_btn.setToolTip("")

    def _clear_footer(self) -> None:
        self.time_label.setText("")
        self.stale_pill.hide()
        self.note_label.setText("")

    @Slot()
    def _update_footer(self) -> None:
        dev = self._state.active_device
        if dev is None or self.stack.currentIndex() != 0:
            return
        meta = self._state.get_metric_meta(self.action_id, dev.id)
        if meta is None:
            return
        clock = time.strftime("%H:%M:%S", time.localtime(meta[0]))
        self.time_label.setText(
            f"Consultado a las {clock} ({relative_time(time.time() - meta[0])}) · {meta[1]} ms · destino: {dev.name}"
        )
        error = self._state.get_metric_error(self.action_id, dev.id)
        self.stale_pill.setVisible(bool(error))
        if error:
            self.stale_pill.setToolTip(f"La última consulta falló: {error}")

    def update_style(self) -> None:
        self.time_label.setTextColor(tokens.LIGHT_PALETTE.text_muted, tokens.DARK_PALETTE.text_muted)
        self.note_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
